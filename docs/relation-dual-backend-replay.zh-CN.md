# 同一 Forth 关系的 Script 与 Groth16 回放

[English](relation-dual-backend-replay.md) · [交付接口设计](project-verification-abi.zh-CN.md)

这个实验用同一份 [`verify-state.fth`](../projects/proof-counter/verify-state.fth) 分别构建直接 Script 和 BLS12-381 Groth16 验证锁。两次回放各自部署、使用不同 outpoint；它们检查同一个公开的 `current → next → route` 关系和相同类型的交易约束，并不产生同一笔交易。当前输入为 19 时，两者期望输出 20 和 route 1。

## 从零生成测试设置并回放

需要 Python 3.11、项目 Python 依赖、固定版 chain-gang、Node.js/npm 和 `npx`。`tools/verify_node.sh` 下载并校验 BSV Node 1.2.3，在隔离 regtest 运行。命令在仓库根目录执行；若端口 18448 已使用，选一个空闲端口。`test_dir` 只保存本次实验，命令结束后终端会打印其路径。

**下面的设置只供本地测试，不能用于生产。** 公开的测试熵和本地测试 ceremony 不提供部署所需的可信设置。Groth16 生产部署应自行建立和验证符合其信任要求的 setup，并确认它与目标电路匹配。

```sh
export PYTHONPATH="$PWD/src:$PWD${PYTHONPATH:+:$PYTHONPATH}"
test_dir="$(mktemp -d "${TMPDIR:-/tmp}/4thgraph-relation-XXXXXX")"
cat > "$test_dir/keys.json" <<'JSON'
{"review":"029161e487c96291e13bb1617803ca688e0cd30f89d92071bc55e55faac43287c2","settle":"036b0d5531304e6c0ee6f5757120c7f3ef6cc877528c1383e7950e79667b0aabf3"}
JSON

python3 -m fourthgraph.verification.circuit_backend \
  projects/proof-counter/verify-state.fth --output "$test_dir/counter.circom"
(
  cd "$test_dir"
  npx --yes --package=circom2@0.2.22 circom2 counter.circom \
    --r1cs --sym --wasm --O1 --prime bls12381
  npx --yes --package=snarkjs@0.7.5 snarkjs powersoftau new bls12381 8 base.ptau
  npx --yes --package=snarkjs@0.7.5 snarkjs powersoftau contribute \
    base.ptau contributed.ptau --name=regtest -e=known-regtest-only-entropy
  npx --yes --package=snarkjs@0.7.5 snarkjs powersoftau prepare phase2 \
    contributed.ptau phase2.ptau
  npx --yes --package=snarkjs@0.7.5 snarkjs groth16 setup \
    counter.r1cs phase2.ptau test.zkey
)

REGTEST_RPC_PORT=18448 bash tools/verify_node.sh --profile raised -- \
  python3 -m fourthgraph.verification.plan projects/proof-counter/verify-state.fth \
  --keys "$test_dir/keys.json" --current 19 --target both --policy allow-direct \
  --replay --output "$test_dir/script-replay.json"

REGTEST_RPC_PORT=18448 bash tools/verify_node.sh --profile raised -- \
  python3 -m fourthgraph.verification.plan projects/proof-counter/verify-state.fth \
  --keys "$test_dir/keys.json" --current 19 --target both --policy require-groth16 \
  --groth16 "$test_dir/test.zkey" "$test_dir/phase2.ptau" \
  --replay --output "$test_dir/groth16-replay.json"

printf 'Reports and test-only setup: %s\n' "$test_dir"
```

第一条命令的唯一可用候选是直接 Script；第二条要求 Groth16。规划器核对设置与本次生成的 R1CS，实际生成和验证证明，然后分别用 chain-gang 和 Node 检查花费。报告记录了选中的布局、实际部署与花费、状态和路由，以及错误终端、跨 outpoint 重放的拒绝结果；Groth16 还检查正确新 preimage 搭配其他 outpoint 的旧证明。两个报告分别记录节点入池、入块和引擎判定。

这些是实验产物，涉及生成的证明密钥、精确 Script 和大体积报告；不需要把它们提交到仓库。发布时应另行决定要包含的清单、构建输入、验收结果和参数，并清晰标明测试设置的性质。

可选运行自动差分测试，复用上面生成的测试设置。它分别在两种后端上测试 `19 → 20` 和 `4294967295 → 0` 回绕，每次独立启动 `raised` regtest，使用 `chronicle-v2` 目标并验证真实交易和错误案例：

```sh
FOURTHGRAPH_RELATION_REPLAY=1 \
FOURTHGRAPH_RELATION_ZKEY="$test_dir/test.zkey" \
FOURTHGRAPH_RELATION_PTAU="$test_dir/phase2.ptau" \
REGTEST_RPC_PORT=18448 \
  python3 -m unittest tests.test_relation_backends_node -v
```

## 验证边界

本电路的 `current`、`next`、`route` 和交易绑定摘要都是公开值；电路没有私有业务输入。这里运行了真正的 Groth16 证明，但**没有证明私有业务数据得到保护**。透明 R1CS 赋值也不提供零知识。此例不实现递归证明、发行溯源、通用 CPN 电路或新合约的持有人授权；也不证明当前 UTXO 仍未花费。交易最终能否部署与确认，仍取决于目标节点、费用和链状态。

此交易产生一个 P2PK 终止输出，以及记录下一状态的零值 `OP_RETURN` 回执；该回执不是可继续花费的状态 UTXO。锁没有检查 `holder` 业务签名。上面的证明与直接路径使用现有 Python 规划器和回放器，还没有接入新的交付 WASM 接口。
