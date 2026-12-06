# Demo-70 管理策略候选

`demo-70-issued-proof-managed-v1` 用一枚已发行代币演示冻结、解冻和持有人再花。发行锚本地固定。Alice 铸造 30 单位，转给 Carol 18 单位，保留 12 单位。管理员先冻结 Carol 收到的实际出点，再从冻结出点解冻。Carol 随后从解除冻结的出点把 18 单位转给 Dave。每笔管理或支付交易携带对本次交易的新证明。

状态由 33 字节压缩公钥和 1 字节数量组成。数量为 1 到 70，最高位设为 1 表示冻结。管理员公钥和证明伴随锁随策略固定。冻结和解冻需要管理员签名，且只允许生成一个保持原持有人和原数量的同策略输出。普通转移和销毁要求活动状态及持有人授权。冻结币的下一步只能是由管理员授权的解冻。管理交易按夹具扣减代币输出中的 100 聪，代币单位保持不变。

## 重跑

使用干净的 [4thGraph 工具链 #240](https://github.com/linzhm/4thGraph/pull/240) 版本 `51645882ee4af490c303a714197d1181af29165b`，并准备 Circom 2.2.3、snarkjs 0.7.6 及 Python 项目依赖。参数使用 Cardano 公开 P18。生成的管理和持有人密钥以及 Groth16 验证密钥均用于测试。 [第一阶段参数](https://github.com/p0tion-tools/cardano-ppot#prepared-and-truncated-files)

```sh
python projects/spv-token/proofs/build_demo70_continuing_proof.py \
  --management-lifecycle --toolchain "$TOOLCHAIN" \
  --circom "$CIRCOM" --snarkjs "$SNARKJS" --ptau "$PTAU" \
  --ptau-sha256 5e14d0c7d096592a2ced33a8a8a331ca9ded1f805f78c1d4cd637aad28b15ab4 \
  --output "$OUTPUT"
```

查看输出目录中的 `continuing-proof-report.json`。其中记录发行锚、策略、管理员公钥、出证参数、精确输入与输出、各笔 Script 判决和出证耗时。拒绝用例覆盖错误和缺失管理员签名、篡改数量、冻结期间普通转移或销毁、缺失证明和沿用前序交易证明。这些交易用合成父交易在本地执行。公网节点政策以及采用链与花费状态由测试网联调单独验收。 [管理验收 #253](https://github.com/linzhm/4thGraph/issues/253) · [Testnet #233](https://github.com/linzhm/4thGraph/issues/233)

四份 `*.operator.json` 各自包含 `action`、`intent`、`signatures`、`proof` 和 `context`，可拆成独立 CLI 的输入文件。`proof.packet` 是证明见证的数据内容。Shell 回放只需独立 CLI 和这些文件，出证器仍可单独运行。 [CLI PR #252](https://github.com/linzhm/4thGraph/pull/252)

## 在隔离节点出块

`managed-demo` 启动一个全新的无对等节点 BSV Node 1.2.3 regtest。它放宽 Script 验证耗时和大小限制，并设置低费率让该测试策略的两输入结算进入本地矿工模板。管理 Demo 使用本地可花费的 coinbase，为发行锚和四笔证明资金交易创建实际父输出。

```sh
bash shared/verify_node.sh --profile managed-demo -- \
  python projects/spv-token/proofs/build_demo70_continuing_proof.py \
  --management-lifecycle --regtest --toolchain "$TOOLCHAIN" \
  --circom "$CIRCOM" --snarkjs "$SNARKJS" --ptau "$PTAU" \
  --ptau-sha256 5e14d0c7d096592a2ced33a8a8a331ca9ded1f805f78c1d4cd637aad28b15ab4 \
  --output "$OUTPUT"

python projects/spv-token/proofs/replay_demo70_regtest_wallet.py \
  --cli "$SPV_TOKEN_CLI" --evidence "$OUTPUT"
```

报告标出节点接受并出块的交易及其费用。`*.view.json` 从节点导出所选链头、交易 Merkle 路径与精确出点观察。Carol 和 Dave 分别用独立钱包验收同一条链。Carol 的钱包从解冻时观测到的出点重建实际入块的再花字节，并在后续视图验证该出点已花费。公网实际中继、入块和资金联测继续在 #233 验收。 [Testnet #233](https://github.com/linzhm/4thGraph/issues/233)

在上述出块命令中追加 `--include-burns`，可以在同一管理策略下继续销毁 Dave 的代币。Dave 先销毁 9 单位，再从实际剩余出点销毁 9 单位。最终链视图记录 Alice 保留的 12 单位找零、Dave 余币已花费和两笔已入块的销毁记录。回放程序逐字节重建两笔销毁，核对 30 单位发行量等于 18 单位累计销毁加 12 单位剩余。 [Demo #231](https://github.com/linzhm/4thGraph/issues/231)
## Signed P2PKH funding

Add `--signed-funding` to the same isolated management run to select `demo-70-issued-proof-managed-p2pkh-v1`. All staged capital outputs use a standard P2PKH lock. The node checks each capital signature, and the token lock authenticates the exact verifier funding transaction and its output Script. The verifier output retains the fixed value committed by this profile. The run exports the deployment manifest and native signing inputs in `deployment.operator.json`.

The independent CLI prepares and assembles the same anchor funding, issuer-rights spend, mint and verifier funding transactions from their exact inputs, commitments and external signatures. Running the wallet replay also checks the managed settlement and onward receipt using the node's original Merkle evidence. The profile is exercised with test-only proving artifacts and the isolated raised-limit fee policy. Qualifying the actual funded public Testnet route remains under [#233](https://github.com/linzhm/4thGraph/issues/233).

### Managed fee budget

For the signed P2PKH fixture, add `--fee-budget "$BUDGET"` and use `shared/verify_node.sh --profile raised` to run with the isolated node's 500 satoshi/kB mining fee setting. The budget file for the verified run was:

```json
{
  "companion_satoshis": 200000,
  "companion_funding_fee_satoshis": 150000,
  "issuance_anchor_satoshis": 13000,
  "issuance_right_satoshis": 5000
}
```

The budget profile pins the companion output amount in the holder Script, ForkID signing view and Groth16 circuit. The issuer's anchor and right amounts preserve explicit fees for the native issuance transactions. Each companion's funding fee is paid by its P2PKH input. The fixture records the byte size and fee of every actual mined transaction. This test uses the isolated node's raised Script time limits and test-only keys. Public Testnet uses the fee and validation policy of the operator's selected node. [Testnet #233](https://github.com/linzhm/4thGraph/issues/233)

### Derive a budget for a different fee floor

Use the measured `managed/continuing-proof-report.json` from the standalone
package and the direct output of `testnet-preflight --node-policy`.
The planner takes the highest reported relay, mempool or mining floor
and adds a configurable byte allowance to each measured transaction. Pass
`--satoshis-per-kb` for an explicit rate. The default allowance is 1,024
bytes per transaction.

```sh
./spv-token testnet-fee-budget --evidence managed/continuing-proof-report.json \
  --preflight "$NODE_PREFLIGHT" --output "$BUDGET"
```

The output feeds `--fee-budget` directly. It also carries the setup and
anchor-funding fees. Existing four-amount budgets use the prior 1,000
satoshi values for those fees. Rebuild the transactions and proofs with
the new budget because the companion value and resulting policy are
committed in Script and the signed spend. For an isolated 1,000
satoshi/kB mining test, set `REGTEST_MINING_FEE_SAT_KB=1000` on the
raised-profile node launcher. The independently mined bytes provide the
final fee check for the rebuilt fixture.

### Recheck deployment and settlement against an isolated node

With the prior budgeted run as `$OUTPUT`, use a CLI that supports native deployment preflight. The replay checks the original signed bytes against the actual current outputs and node Scripts on a fresh peerless BSV regtest. The runner submits to that isolated node after recording the read-only verdict and exports fresh block and onward outpoint evidence. The CLI's Testnet network and checkpoint checks remain part of the public entry point.

The replay also obtains the onward transaction's Merkle receipt via the node RPC and exports a spent parent's receipt from its signed bytes and height. It verifies both packets through the managed recipient path against the same adopted tip. The resulting `onward.receipt.json` and `source.receipt.json` use the same format as `testnet-receipt`.

The replay separately imports Carol's exact receipt into a local wallet and prepares her onward payment only after checking that both the token and verifier funding outputs are unspent at the sampled node tip. It assembles the original mined bytes from that wallet's input. After confirmation it independently stores Dave's receipt and confirms Carol's exact input was spent. `live-wallets.json` records both verdicts, the inputs selected at preparation, and rejection when the spent source is used for another plan.

```sh
PYTHONPATH="projects/spv-token/acceptance:projects/spv-token/reference:projects/spv-token/recursion:projects/groth16/reference:.:$TOOLCHAIN/src" \
  bash shared/verify_node.sh --profile raised -- \
  python projects/spv-token/proofs/replay_demo70_deployment_node.py \
  --cli "$SPV_TOKEN_CLI" --evidence "$OUTPUT" --output "$REPLAY_OUTPUT"
```

### 五跳续接测量

在上述回放命令加上 `--renewal-toolchain "$TOOLCHAIN" --renewal-snarkjs "$SNARKJS"`。回放先在两个独立钱包验证 12 单位找零的原始发行路径并记录检查点，然后移除这两个测试库的路径记录。每跳用同一策略生成新的无找零支付和 Groth16 证明，在独立 BSV regtest 检查和出块。两个钱包各从本地检查点、直接父交易和本跳链证据验证新出点。

`renewal/summary.json` 按跳记录结算和资金交易、直接父交易、见证文件、证明包、回执的字节数，以及生成见证和出证的合计耗时。出证使用原始 `prover-manifest.json` 中匹配该策略的制品。新钱包从发行锚重建信任所需的可携带递归凭证继续在 #228 验收。 [新出证与凭证续接 #228](https://github.com/linzhm/4thGraph/issues/228)
