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

The runner specializes a pinned copy of the [shared prover](../../plonky3-stark-verifier/reference/prover/src/main.rs)
in a temporary directory and matches its constraints in a 4thGraph Script
backend. The [Goldilocks profile](../../goldilocks-stark-verifier/docs/spec.en.md)
keeps 16 trace rows, 64 FRI queries and four folds. The transcript uses
a separate Namespace domain with a fixed synthetic round and Zone.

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

## 租约转让中的链上核验

隔离节点在高度 102 创建合成 Lease，在高度 103 确认转让。Lease 输入先执行完整 Goldilocks STARK 验证器，再执行原有签名及后继输出检查。节点脚本检查拒绝缺证和改证，只有有效交易送入区块。回执中的耗时为本地 chain-gang 检查，费用按夹具固定。

证明只覆盖指定轮次和 Zone 下的公开额度算术，初始 20、每步加 10、15 步后为 170。相同语句可复用证明，交易授权仍依赖签名。不能据此认定实际发生了 15 次续期。测试直接创建状态，未走分配、拍卖或真实资产来源证明。脚本仅支持测试转让，不能部署为通用 Lease。

资产交易还须绑定网络、策略、名称代际、确切出点、当前状态、操作和有序后继承诺。出售须同时约束买方交付和卖方收款。借贷须明确排他质押、放款、还款解押与清算规则，处理父域到期、委派终止和质押期间续期。本实验没有选择或实现借贷政策。
