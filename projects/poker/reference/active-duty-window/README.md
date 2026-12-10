# Poker active-chain duty start

[Issue #418](https://github.com/linzhm/4thGraph/issues/418) · [Parent #403](https://github.com/linzhm/4thGraph/issues/403) · [Archived timing cases](../../versions/obligation-timing-regtest/README.md)

The candidate remains **BLOCKED**. Its Script verifies the reference spend, its signer or payout, and the inclusion commitment in a supplied branch. The experiment still needs an enforceable binding between the proved inclusion and the current active-chain duty outpoint. It also needs an enforceable lower bound measured from material readiness.

The [material-bearing coinbase alternative](material-ticket.md) checks whether carrying the complete publication in the actual Default input can supply that binding.

The [Default timing design proposal](default-design.md) records the native sequence control and the resulting acceptance boundary.

## Replay

Use Python 3.14 and the repository's pinned chain-gang 0.13.2 build at `74676b9c002c452e7f21a9ed9265f4972bef03f6`. From the repository root:

```sh
out=$(mktemp)
PYTHONPATH=src:. uv run --no-project --python 3.14 \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_active_duty_window.py "$out"
cmp "$out" projects/poker/reference/active-duty-window/receipt.json
```

The [runner](../check_active_duty_window.py) uses the [synthetic coinbase-candidate fixture](coinbase-candidate.json) and existing archived transactions. The synthetic fixture comes from the local Poker proof of concept and contains only test vectors. The runner checks its SHA-256, the exact Default outpoints, the two-leaf Merkle roots and the supplied header hashes. The [receipt](receipt.json) records exact engine outcomes and independent chain-event verdicts. Both archived zero-block traces replay with chain-gang using their recorded transaction graph and heights.

| Offline check | Result |
| --- | --- |
| Signed response | Script accepts the same valid response at heights 111 and 209 and rejects the wrong key. |
| First candidate Default | The same transaction bytes pass Script at heights 110, 209 and 210 given the supplied parents. |
| Re-inclusion at 111 | The replacement Default passes Script at both 210 and 211 with its supplied parents. Changed payout fails `OP_EQUALVERIFY`. Omitting a required parent produces a request error. |
| Chain-event model | An active coinbase at 110 can mature at 210, and a replacement at 111 can mature at 211. The model rejects old evidence after a branch change, a missing active duty, and a mature coinbase associated with a different duty block. |
| Material availability | With two duty confirmations and a five-block minimum, readiness at 204 leaves five blocks before 210, while readiness at 205 leaves four. Unknown materials or failed chain or relay assumptions leave the case ineligible or uncertain. |

The [BSV v1.2.3 input check](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/validation.cpp#L2442-L2452) enforces maturity against the coin's creation height in the node's view. The [100-block maturity constant](https://github.com/bitcoin-sv/bitcoin-sv/wiki/Consensus-Limits#coinbase-maturity) applies to that coin. The chain-gang invocation here checks input scripts against supplied prevouts and heights. The chain-event model receives the active-chain inclusions from fixtures and applies the maturity rule independently. Model eligibility is conditional on those facts and is no evidence of node admission.

For this fixture, the duty start `S` is the later of the required-confirmation height and the material-ready height. The usable response blocks start at `S + 1`. A five-block window requires that the earliest Default height be at least `S + 6`. The five-block minimum and depth of two are fixture values. Timing in wall-clock time and actual inclusion additionally depend on material dissemination, relay, fee and block-production assumptions.

## 简体中文

候选归责方案仍为 **BLOCKED**。同一笔 Default 在 110、209 和 210 高度使用相同父交易均可通过 chain-gang 的 Script 检查。币基输入成熟约束的是该输入的活动链出块高度。要据此归责，还须证明义务出点与票据在同一活跃链区块内确立，并在义务材料就绪后留下完整响应窗口。

链事件模型把活跃链事实作为显式夹具输入，验证旧分支、错区块、回滚与材料迟到。样例取两次确认和五个后续响应区块。材料在 204 就绪、Default 于 210 取得资格时，可用 205–209 共五块。材料晚到至 205 时只剩四块。复现命令与逐笔 JSON 回执见上文。
