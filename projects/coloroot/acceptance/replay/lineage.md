# 已确认收款的 zk 溯源演示

[协议](../../docs/spec.zh-CN.md) · [Protocol](../../docs/spec.en.md) · [RISC Zero 工具链](lineage-risc0.md)

收款端核对指定 `txid:vout`、金额、公钥、发行锚和交易所在区块。RISC Zero 收据认证同一笔实际交易的染色币来源。收款时只读取本笔交易及其包含证据和收据。本机采用的 BSV 链提供真实区块哈希，并承担签名与共识有效性的验证。当前花费状态需单独观察。

`lineage.py verify --trusted-tip-height` 按本机已认可的链尖计算确认数。省略链尖参数时，已验证的区块包含给出至少一次确认。归档回放使用保存的可信链尖，当前花费状态单独记录为 `unknown`。

## 从空目录复验已确认发行

下面的测试区块哈希来自原始隔离 BSV Node 1.2.3 的已验证链。应用应从自己采用的有效 BSV 链提供区块哈希。`CHECKPOINT_VERIFY` 是 SPV Token 固定版本的验证器可执行路径。 [构建验证器](lineage-risc0.md)

```bash
export PYTHONPATH="$PWD/src"
proof_dir=projects/coloroot/versions/v0.1.2
profile=projects/coloroot/versions/v0.1.1/settlement-profile.json
out=projects/coloroot/workspace/cold-lineage
mkdir -p "$out"
case_name=issuance
xz -dc "$proof_dir/$case_name-receipt.bin.xz" > "$out/receipt.bin"
xz -dc "$proof_dir/$case_name-transaction.bin.xz" > "$out/transaction.bin"
read -r target sats owner image_id < <(python -c '
import json, sys
claim = json.load(open(sys.argv[1]))[sys.argv[2]]["recipient"]
print(claim["outpoint"], claim["colored_sats"], claim["owner_key"], claim["image_id"])
' "$proof_dir/lineage-evidence.json" "$case_name")
python projects/coloroot/acceptance/replay/lineage.py verify --profile "$profile" \
  --target "$target" --expected-sats "$sats" --expected-owner "$owner" \
  --transaction "$out/transaction.bin" --proof "$out/receipt.bin" \
  --inclusion "$proof_dir/$case_name-inclusion.json" \
  --active-headers "$proof_dir/trusted-regtest-headers.json" \
  --checkpoint-verify "$CHECKPOINT_VERIFY" --approved-image-id "$image_id"
```

发行收据为 223,290 B。实测出证 185.59 秒，独立验真约 13 毫秒。错误金额、公钥、image ID，以及把同一份证明换到另一枚金额相同的已确认币，都被拒绝。 [实测回执](../../versions/v0.1.2/lineage-evidence.json)

## 出证

支付方用自己的交易材料生成私有见证。`$TARGET` 是钱包指定的实际收款出点。可用本项目归档或 [结算演示](README.md) `--mine` 产生的实际原文及本机策略。

```bash
export PYTHONPATH="$PWD/src"
release=projects/coloroot/versions/v0.1.2
settlement=projects/coloroot/versions/v0.1.1
out=projects/coloroot/workspace/prove-lineage
mkdir -p "$out"
python projects/coloroot/acceptance/replay/lineage.py prepare \
  --transactions "$settlement/transactions.json.xz" \
  --profile "$settlement/settlement-profile.json" --target "$TARGET" \
  --witness "$out/witness.bin" --journal "$out/journal.bin"
xz -dc "$release/lineage-image.bin.xz" > "$out/image.bin"
python projects/coloroot/acceptance/replay/lineage_risc0.py --toolchain "$CR_RISC0_TOOLS" prove \
  --image "$out/image.bin" --approved-image-id "$APPROVED_IMAGE_ID" \
  --witness "$out/witness.bin" --journal "$out/journal.bin" --receipt "$out/receipt.bin"
```

归档镜像的批准 ID 与 SHA-256 记录在策略文件。原生测试用同一份 Rust 溯源关系验证发行、异父分支与合并，并拒绝替换祖先索引、缺少任一父币、同锁同金额的假发行以及分支双花。证明配置最多使用 64 笔前序数据和 8 MiB 见证。新的收据由支付方重新读取所需交易生成。 [策略文件](../../versions/v0.1.2/lineage-profile.json) · [溯源测试](test_lineage.py)

## 递归续证试验

续证发送端从本笔定稿交易提取实际代币输入，为每个输入按 `vin` 顺序指定一份获准的前序收据。当前定稿交易仍按原始字节参与哈希。算法只读取本笔定稿交易及前序收据与输出字段。原始结算见证本身可能包含直接父数据。钱包核验外层续证 image ID，并用同一个 ID 和获准的基础 image ID 重建 journal。合并续证必须核对两个前序声明。

用 `lineage_risc0.py --toolchain "$CR_RISC0_TOOLS" build --renewal --build-dir "$BUILD"` 构建续证镜像。`parents.json` 是按实际代币输入排序的 JSON 数组，每个对象包括 `kind`、`outpoint`、`colored_sats`、`owner_key` 和 `receipt`。`kind` 为 `0` 表示基础溯源收据，为 `1` 表示续证收据。`receipt` 可使用相对于该 JSON 的路径。

```bash
python projects/coloroot/acceptance/replay/lineage_renewal.py --profile "$PROFILE" \
  --transaction "$CURRENT_TX" --target "$TARGET" --parents "$PARENTS" \
  --renewal-image-id "$RENEWAL_IMAGE_ID" --base-image-id "$BASE_IMAGE_ID" --output "$OUT"
cargo build --locked --manifest-path projects/coloroot/acceptance/replay/lineage_guest/renewal_host/Cargo.toml
host=projects/coloroot/acceptance/replay/lineage_guest/renewal_host/target/debug/colorroot-renewal-host
"$host" execute "$R0VM" "$BUILD/renewal-image.bin" "$OUT/witness.bin" \
  "$OUT/journal.bin" "$RENEWAL_IMAGE_ID" - "$OUT/assumptions.json"
"$host" prove "$R0VM" "$BUILD/renewal-image.bin" "$OUT/witness.bin" \
  "$OUT/journal.bin" "$RENEWAL_IMAGE_ID" "$OUT/renewed-receipt.bin" "$OUT/assumptions.json"
```

收款端用 `lineage.py verify` 核验续证收据时，将 `--approved-image-id` 设为续证 image ID，并增加 `--approved-base-image-id`。

CR03 首笔已确认付款递归认证了真实的发行收据。独立收款进程验真 223,290 B 收据，耗时约 13–17 ms，读取的祖先交易为零。CPU 出证约 217 秒。将发行收据换给同金额的付款出点，或替换获准的基础或续证 image ID，都会被拒绝。 [实测回执](../../versions/v0.1.3/lineage-evidence.json) · [续证接口](lineage_renewal.py) · [续证 guest](lineage_guest/zkvm/src/bin/colorroot-lineage-renewal-guest.rs)

用真实付款收据执行再花，guest 写出了预期 journal。删除该实际 `vin 0` 的收据，或替换为同一获准镜像下另一个出点的真实收据，原生续证宿主都会拒绝。异父合并的 guest 执行使用两份真实父币收据，缺少 `vin 0` 或 `vin 1` 任一收据都被拒绝。 [原生续证拒绝回执](../../versions/v0.1.3/renewal-guard-checks.json)

## 可续跑的收付款演示

`lineage_relay.py` 从归档发行收据开始，按已签名并入块的交易依次续证首次付款、收款再花、拆分、两路分别转付和异父合并。拆分的两个 `vout` 各有独立的收据。每个收款端在空目录的独立进程中复验本笔原文、包含证据和收据。区块哈希从本机预配置的 regtest 区块哈希沿归档头链向前核对。收款端分别记录包含和当前花费状态。

```bash
python projects/coloroot/acceptance/replay/lineage_relay.py --output "$OUT/relay" \
  --checkpoint-verify "$CHECKPOINT_VERIFY" --renewal-host "$host" --r0vm "$R0VM" \
  --renewal-image "$BUILD/renewal-image.bin" --renewal-image-id "$RENEWAL_IMAGE_ID" \
  --through merge
```

用 `--through issuance` 只复验已归档发行。用 `--through payment` 或 `--through respend` 运行至指定阶段。用 `lifecycle.py --mine --payment-series` 生成五次等形状付款，再用 `--through hop-5` 检查完整五跳。新运行需要匹配自身发行的基础收据和本机认可的头链。再次运行同一输出目录会先独立复验已存在的收据。已有回执可使用获准的 image ID 和验证器直接验真。每笔回执分别记录交易、证明和包含证据的字节数。CPU 出证环境可用 `COLORROOT_SEGMENT_PO2` 调整续证宿主的分段上限。 [演示入口](lineage_relay.py)

## 从空目录复验 CR03 归档收据

用随版本固定的测试策略和头链，从空目录复验发行、连续两次付款、拆分的两个输出、两路转付和异父合并。拆分的两个出点分别获得 4,000 和 6,000 染色聪。交换两个 `vout` 的收据会被拒绝。合并结果为 10,000 染色聪，收据为 223,290 B，收款材料共 348,354 B。本机 CPU 出证约 415 秒，实测本机凭证核验约 12 ms。应用应独立配置认可的网络、策略和 image ID。 [已验证的收据](../../versions/v0.1.3/lineage-evidence.json)

```bash
export PYTHONPATH="$PWD/src"
release=projects/coloroot/versions/v0.1.3
out=projects/coloroot/workspace/cold-batch-lineage
read -r base_id renewal_id < <(python -c '
import json, sys
profile = json.load(open(sys.argv[1]))
print(profile["guest_image_id"], profile["renewal_guest_image_id"])
' "$release/lineage-profile.json")
python projects/coloroot/acceptance/replay/lineage_relay.py --archive "$release" \
  --active-headers "$release/trusted-regtest-headers.json" \
  --base-image-id "$base_id" --renewal-image-id "$renewal_id" \
  --checkpoint-verify "$CHECKPOINT_VERIFY" --output "$out" --through merge
```

续证时可解压归档的 `renewal-image.bin.xz`，并提供 `--renewal-image`、`--renewal-host` 和 `--r0vm`。新发行需要自身的基础收据。

将以上命令的 `release` 切换到 `projects/coloroot/versions/v0.1.4`、`--through` 切换到 `hop-5`，即可复验独立发行后五笔同形状付款。五跳各转移 10,000 染色聪，收据恒为 223,290 B。包含本笔原文和区块证据的完整收款材料为 258,124–258,127 B。每跳由 CPU 出证约 213–217 秒，原生验真约 12–14 ms。收款进程额外读取祖先交易为零。 [五跳实测回执](../../versions/v0.1.4/lineage-evidence.json)

用 `lineage.py prepare` 构造有界见证时，CR03 从实际 `vin` 核对获准批次出点。合并见证为 340,111 B，使用 3 个 zkVM 分段。旧版相同形状为 4,648,101 B 和 22 个分段。这组数字来自有界 guest 执行，单独记录于续证耗时与收据大小。 [CR03 溯源镜像](../../versions/v0.1.3/lineage-profile.json) · [执行记录](../../versions/v0.1.3/lineage-execution.json)
