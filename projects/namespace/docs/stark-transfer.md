# STARK verification in a synthetic Lease transfer

[简体中文](#租约转让中的链上核验) · [Node receipt](measurements/stark-transfer-regtest.json) · [Runner](../reference/verify_stark_transfer.py)

A disconnected Apple Container BSV 1.2.3 regtest mined a synthetic Lease
at H102 and its transfer at H103. The Lease input executed the full
Goldilocks Plonky3 verifier before the owner and successor checks. The
sponsor signed separately. Only the valid transaction was submitted.
Node `verifyscript` accepted both inputs and rejected the Lease input
with either a missing or changed proof. The sponsor remained valid.
The runner checked the old outpoint was spent and the new lock confirmed.

| Component | Bytes |
| --- | ---: |
| Native proof | 71,984 |
| Packet including inverse hints | 73,008 |
| Added gate | 137,922 |
| Lease lock including gate | 139,766 |
| Mined transfer | 352,961 |

The 250,000 sat fee was fixed for this isolated fixture. The recorded
11.02 ms is a single local chain-gang all-input check, excluding mining
and node RPC. Node limits were raised as in the existing Namespace runner.
This increases costs relative to the ordinary 1,844 B Lease.

## What the transaction enforces

The runner uses the pinned shared [running-sum AIR](../../plonky3-stark-verifier/reference/prover/src/main.rs)
directly and changes only its transcript domain in a temporary prover
copy. The [Goldilocks profile](../../goldilocks-stark-verifier/docs/spec.en.md)
keeps 16 trace rows, 64 FRI queries and four folds. The Namespace transcript
still binds the fixed synthetic round and Zone. Neither the existing
Script gate nor the proof format changes.

The trace starts at (10, 20). Each step keeps the increment and adds it to
the credit balance. Row 16 ends at 170. This public arithmetic is trivial
to recompute. Its purpose is to exercise an actual proof in a spend.
The gate checks that the spent state has that round, Zone and credit value,
and requires the transfer action. The ordinary signed Lease logic checks
the exact inputs, new owner, preserved state and continuing lock.
The proof is reusable for that fixed statement. The signatures authorize
the transaction. It does **not** prove that fifteen renewals occurred.

This transfer-only fixture bypasses allocation by creating the test state
directly. It cannot replace an ordinary Lease or enable sale, renewal or
lending. The proof is public and different from the [reward STARK](stark-rewards.md).
No production soundness level or zero-knowledge property is claimed.

## Requirements before asset use

A live design must bind the independently approved verifier and public
statement to the network, policy, name, generation, exact Lease outpoint,
current state, permitted action and ordered successor commitments. Use
non-circular encodings that exclude the proof itself. Preserve the required
party signatures and the checks on the actual transaction.

For sale, require buyer delivery and the agreed seller payment together.
For secured lending, require exclusive encumbrance, matching disbursement,
and distinct rules for repayment, release and liquidation. Address parent
expiry, loss of delegation and renewal while collateral is locked before
enabling loans. Historical proof cannot supply a missing consensus time
rule or reverse a payment. No such lending policy is selected here.

## Transport size and security boundary

The [offline path experiment](../reference/measure_stark_paths.py) uses
the same prover and public inputs. It derives all 64 indices from the
original transcript. For each tree it sends each required coordinate once,
then omits hashes computable from ordered children or full PCS rows.
FRI sibling values alone do not constitute full leaves. The decoder
restores every repeated query in order. This codec does no authentication.
A consumer must still verify the expanded proof against its own statement.

Two local builds produced the same native SHA-256
`cc7f45e4b6f7a94188fdf86e4814e05f2c9396400cbd45ef4ebf1965f4ca32a6`.
The pre-merge prover at `9387aef` and the updated pinned prover both
natively accepted the same credit statement and rejected an altered
public result before exporting that exact digest. The generated Script
gate also matched byte for byte (137,922 B). A single wall-clock sample
per native binary invocation was 415.0 ms and 460.4 ms, respectively,
including startup, proving, both native checks and proof output. Those
are not verification-only timings or a speed comparison; compilation,
Script replay and node activity are not included in the samples.

The sample has 48 distinct indices. Its 71,984 B become 19,264 B by
coordinate sharing, then 10,656 B after hash reconstruction. This is
sample-dependent. Both native proof and 73,008 B Script packet round-trip
byte for byte. The current transaction saves zero bytes. The Lease
[owner preimage and successor](../reference/namespace_project/direct_fixed_lease.py)
both carry the verifier. Holding other lengths fixed and retaining hints,
a future direct decoder adding D bytes of net lock code would save about
61,328 − 2D bytes per transfer. Break-even is 30,664 B. Measure the actual
transaction, stack and validation latency before adopting a different lock.

The [profile](../../goldilocks-stark-verifier/docs/spec.en.md) and
[transcript](../../plonky3-stark-verifier/docs/spec.en.md) use
domain-separated SHA-256, a quadratic extension of the Goldilocks field,
16 trace rows, a 128-point evaluation domain, four binary folds, sampling
with replacement and no grinding. The extension has nearly 128 bits of
cardinality. Generic classical SHA-256 collision work is about 2^128.
Neither gives an end-to-end soundness bound. For a fixed inconsistent
fraction δ and ideal independent indices, the miss term is (1−δ)^64.
Bounding δ, AIR and opening errors, folding, adaptive Fiat–Shamir attempts
and composition over many spends requires a separate argument. The
observed duplicate count does not change the sampling rule. Do not infer
security bits by multiplying query count by log blowup. The separate
[reward experiment](stark-rewards.md) cites a conjectured 97-bit target
for RISC Zero, not this verifier. There is no BN254 pairing or trusted
setup here. Public proofs and ordinary secp256k1 authorization confer
neither confidentiality nor system-wide post-quantum security.

## Reproduce

Use Python 3.13, Rust 1.95.0 and the cached dependencies of the shared
Plonky3 prover and Namespace. The runner uses public fixture keys only.
Omit `--node` for offline chain-gang checks. The node mode needs Apple
Container and the pinned image in the [isolated runner](../reference/verify_node.py).

```sh
PYTHONPATH=src uv run --offline --no-project --python 3.13 \
  --with-requirements tools/requirements-chronicle.txt --with cryptography==50.0.0 \
  python projects/namespace/reference/verify_stark_transfer.py --node
```

For transport sizing only, use the same command above with
`projects/namespace/reference/measure_stark_paths.py` as the Python entry
and omit `--node`. This path generates and natively verifies the proof
without constructing or signing a spend.

## 租约转让中的链上核验

隔离节点在高度 102 创建合成 Lease，在高度 103 确认转让。Lease 输入先执行完整 Goldilocks STARK 验证器，再执行原有签名及后继输出检查。节点脚本检查拒绝缺证和改证，只有有效交易送入区块。回执中的耗时为本地 chain-gang 检查，费用按夹具固定。

证明只覆盖指定轮次和 Zone 下的公开额度算术，初始 20、每步加 10、15 步后为 170。相同语句可复用证明，交易授权仍依赖签名。不能据此认定实际发生了 15 次续期。测试直接创建状态，未走分配、拍卖或真实资产来源证明。脚本仅支持测试转让，不能部署为通用 Lease。

资产交易还须绑定网络、策略、名称代际、确切出点、当前状态、操作和有序后继承诺。出售须同时约束买方交付和卖方收款。借贷须明确排他质押、放款、还款解押与清算规则，处理父域到期、委派终止和质押期间续期。本实验没有选择或实现借贷政策。

### 路径压缩与安全边界

现行入口直接复用共享 running-sum AIR，只替换 Namespace transcript 域，不增添第二套约束。固定原生证明摘要、73,008 字节见证包和 137,922 字节固定门均未变；未重跑签名、入池或节点。

用上方同一 Python 环境执行 `projects/namespace/reference/measure_stark_paths.py`，不加节点参数。两次离线出证的摘要相同。保留全部 64 次有放回查询，样本命中 48 个不同位置。按树、层和位置共享数据后，71,984 字节降至 19,264 字节，再由完整行或有序子节点重建哈希，降至 10,656 字节。压缩比例随证明变化。解压后原证与 73,008 字节见证包逐字节一致。仍须独立验原证，当前交易没有缩小。若保留逆元提示，解码逻辑在签名原像和后继锁各计一次，其他长度不变时，新增净脚本须小于 30,664 字节才有收益。还须实测栈与验证延迟。

Goldilocks 二次扩域大小接近 2^128，SHA-256 通用经典碰撞工作量约 2^128。两者都不能直接给出整套证明的可靠性。固定错误比例 δ 时，理想独立抽样全部漏检的概率为 (1−δ)^64。当前 16 行、128 点、四轮二折、无额外工作量的配置仍须界定距离、约束与开点误差、折叠、Fiat–Shamir 多次尝试及多笔组合。不能把命中位置数或查询次数直接换算为安全位数。链下奖励实验的 97 位推测目标只适用于其 RISC Zero 参数。这里无需 BN254 配对或可信设置，证明公开，交易仍依赖 secp256k1 签名，不能宣称整套系统抗量子或保密。
