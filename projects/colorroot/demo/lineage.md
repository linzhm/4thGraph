# 已确认收款的 zk 溯源演示

[协议](../docs/spec.zh-CN.md) · [Protocol](../docs/spec.en.md) · [RISC Zero 工具链](lineage-risc0.md)

收款端核对指定 `txid:vout`、金额、公钥、发行锚和交易所在区块。RISC Zero 收据认证同一笔实际交易的染色币来源。收款时只读取本笔交易及其包含证据和收据。本机采用的 BSV 链提供真实区块哈希，并承担签名与共识有效性的验证。当前花费状态需单独观察。

## 从空目录复验已确认发行

下面的测试区块哈希来自原始隔离 BSV Node 1.2.3 的已验证链。应用应从自己采用的有效 BSV 链提供区块哈希。`CHECKPOINT_VERIFY` 是 SPV Token 固定版本的验证器可执行路径。 [构建验证器](lineage-risc0.md)

```bash
export PYTHONPATH="$PWD/src"
proof_dir=projects/colorroot/versions/v0.1.2
profile=projects/colorroot/versions/v0.1.1/settlement-profile.json
out=projects/colorroot/workspace/cold-lineage
mkdir -p "$out"
case_name=issuance
xz -dc "$proof_dir/$case_name-receipt.bin.xz" > "$out/receipt.bin"
xz -dc "$proof_dir/$case_name-transaction.bin.xz" > "$out/transaction.bin"
read -r target sats owner image_id < <(python -c '
import json, sys
claim = json.load(open(sys.argv[1]))[sys.argv[2]]["recipient"]
print(claim["outpoint"], claim["colored_sats"], claim["owner_key"], claim["image_id"])
' "$proof_dir/lineage-evidence.json" "$case_name")
python projects/colorroot/demo/lineage.py verify --profile "$profile" \
  --target "$target" --expected-sats "$sats" --expected-owner "$owner" \
  --transaction "$out/transaction.bin" --proof "$out/receipt.bin" \
  --inclusion "$proof_dir/$case_name-inclusion.json" \
  --active-headers "$proof_dir/trusted-regtest-headers.json" \
  --checkpoint-verify "$CHECKPOINT_VERIFY" --approved-image-id "$image_id"
```

发行收据为 223,290 B。实测出证 185.59 秒，独立验真约 13 毫秒。错误金额、公钥、image ID，以及把同一份证明换到另一枚金额相同的已确认币，都被拒绝。 [实测回执](../versions/v0.1.2/lineage-evidence.json)

## 出证

支付方用自己的交易材料生成私有见证。`$TARGET` 是钱包指定的实际收款出点。可用本项目归档或 [结算演示](README.md) `--mine` 产生的实际原文及本机策略。

```bash
export PYTHONPATH="$PWD/src"
release=projects/colorroot/versions/v0.1.2
settlement=projects/colorroot/versions/v0.1.1
out=projects/colorroot/workspace/prove-lineage
mkdir -p "$out"
python projects/colorroot/demo/lineage.py prepare \
  --transactions "$settlement/transactions.json.xz" \
  --profile "$settlement/settlement-profile.json" --target "$TARGET" \
  --witness "$out/witness.bin" --journal "$out/journal.bin"
xz -dc "$release/lineage-image.bin.xz" > "$out/image.bin"
python projects/colorroot/demo/lineage_risc0.py --toolchain "$CR_RISC0_TOOLS" prove \
  --image "$out/image.bin" --approved-image-id "$APPROVED_IMAGE_ID" \
  --witness "$out/witness.bin" --journal "$out/journal.bin" --receipt "$out/receipt.bin"
```

归档镜像的批准 ID 与 SHA-256 记录在策略文件。原生测试用同一份 Rust 溯源关系验证发行、异父分支与合并，并拒绝替换祖先索引、缺少任一父币、同锁同金额的假发行以及分支双花。证明配置最多使用 64 笔前序数据和 8 MiB 见证。新的收据由支付方重新读取所需交易生成。 [策略文件](../versions/v0.1.2/lineage-profile.json) · [溯源测试](test_lineage.py)
