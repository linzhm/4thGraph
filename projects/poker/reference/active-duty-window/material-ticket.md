# Publish the duty material in the Default input

[Issue #418](https://github.com/linzhm/4thGraph/issues/418) · [Previous candidate](README.md)

This alternative is **conditional on an already protected duty and bounded material retrieval**. Default spends the ordinary duty outpoint and a coinbase output. The coinbase transaction itself carries the full public material and the exact ordinary duty outpoint. This replaces the earlier candidate's separate header and inclusion witness with a publication carried by an actual input. A successful active-chain spend of that input implies that its exact parent transaction, including the material, is in the active UTXO history.

The [Forth covenant](../../forth/material-ticket.fth) authenticates the BIP143 preimage and checks the exact ticket bytes and both input outpoints. It also binds the 90,000 satoshi payout. It verifies that the witness's coinbase serialization begins with one null input and contains exactly the fixture's public data and required ticket output layout. The node contextual checks bind the coinbase to its [creation height](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/validation.cpp#L5643-L5657) and enforce [coinbase maturity](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/validation.cpp#L2442-L2452). Chain-gang verifies the Script at supplied heights. The chain-event model supplies UTXO membership, maturity and readiness independently.

## Replay

From the repository root with Python 3.14, use the repository's pinned chain-gang 0.13.2 at `74676b9c002c452e7f21a9ed9265f4972bef03f6`:

```sh
out=$(mktemp)
PYTHONPATH=src:. uv run --no-project --python 3.14 \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_material_ticket.py "$out"
cmp "$out" projects/poker/reference/active-duty-window/material-ticket.json
```

The [recorded receipt](material-ticket.json) includes the full serialized transaction graph and the corresponding Script and model verdicts. The fixture uses a synthetic starting UTXO, public test keys, two-byte coinbase heights, a fixed public material string and a 2,000 satoshi ticket. It outputs a 1,215-byte lock. The model uses two confirmations and a five-block response minimum as test values.

| Check | Result |
| --- | --- |
| Exact public material | Script accepts the fixture with the complete material and correct duty prevout. Script rejects altered or missing material, wrong duty, wrong actual ticket, changed payout and a response signed with the wrong key. |
| Immature case | The same valid Default passes the Script at 1199 and 1200. The separate maturity check in the model permits the 1100 ticket from 1200. |
| Replacement ticket | The old Default has an unresolved parent if only the replacement UTXO exists. The material must be carried by the replacement coinbase at 1101, which moves maturity from 1200 to 1201. |
| Late ordinary duty | The same Default also passes Script with the duty creation height changed from 1098 to 1200. Its ticket is already mature at 1200, so the model has zero response blocks. |
| Late retrieval | Material readiness at 1194 leaves blocks 1195–1199. Readiness at 1195 leaves only four. Readiness with respect to the responding party requires a data-delivery and fee/inclusion bound. |

For a duty that stays protected throughout the modeled reorg range, the positive fixture leaves 98 subsequent response blocks after the second ticket confirmation. The model measures usable slots from the later of confirmation and material readiness. The publication guarantee improves on the original candidate. The general late-predecessor requirement remains **BLOCKED** because the ordinary duty can first appear, or reappear, after the ticket's clock has started. A complete solution needs an enforceable relation requiring the current duty to be active before its timer begins.

The fixture isolates public material. A miner must include it in a coinbase, and the test ticket uses an anyone-can-spend output to isolate the maturity check. An absent or spent ticket prevents Default. Material dissemination, ticket availability and production economics remain separate from the safety result.

## 简体中文

候选把完整公开材料和当前义务出点写入 Default 必须消费的那笔币基交易，从而把材料发布绑定到实际输入。原票据在重组后缺失时无法使用旧 Default，替代票据会按自己的创建高度成熟。已稳定的义务加有界材料获取可以保留足额响应窗口。若普通义务直到票据成熟才首次确认或重新出现，同一笔 Default 的 Script 仍然有效，窗口可以为零。因此该方案可作为受限配置的研究候选，通用归责继续阻塞。
