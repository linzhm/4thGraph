# Default timing and funding authorization

[Issue #418](https://github.com/linzhm/4thGraph/issues/418) · [Timing evidence](README.md) · [Material ticket](material-ticket.md)

The accepted state separation records a pending obligation independently of authorization for a punitive Default. The game engine can derive the current obligor and the exact proposed settlement. Enabling the spend also requires a verifiable active-chain obligation, complete usable material, and a contract-enforced minimum window. A client countdown can describe pending work. Poker targets BSV.

## Accepted state separation

1. Bind the candidate obligation to the exact hand, sequence, actual protected outpoint and usable material. The publication must carry the data needed to respond and bind it to that outpoint. Record a pending obligation if its required confirmation or material is missing. A legally authorized response can still compete when its own spending conditions hold.
2. Arm a deduction only with evidence the contract can enforce. Define start `S` as the later of the chain confirmation requirement and the time the material is available under the agreed availability bound. With a minimum of `W` complete subsequent block slots, the earliest Default is `S + W + 1`. A chain change that displaces this activation must invalidate the old authority. A true relative delay would need to start from a state that carries the complete material or otherwise authentically establishes readiness.
3. Treat a punitive Default as unavailable in the current funded profile until that spending condition is proven. Keep the timing work blocked while the settlement integration can exercise legal responses, FoldAndRelease and normal authorized settlement. A funded release needs an independently accepted unilateral path for unresolved funds. Designing a no-fault unwind requires agreement on the unallocated pot, vested claims, paid refunds, fees and strategic-abort incentives.

The rules-engine integration already requires separate evidence for a Default and rejects actor signatures or bare digests as insufficient evidence. The final funding covenant still has to enforce that requirement. [Signed-rule draft](https://github.com/linzhm/4thGraph/pull/416) · [Settlement integration](https://github.com/linzhm/4thGraph/issues/405)

## Historical BSV sequence control

The [BSV Genesis rules](https://github.com/bitcoin-sv-specs/protocol/blob/master/updates/genesis-spec.md#sunset-op_checklocktimeverify--op_checksequenceverify) and [SV Node v1.2.3 interpreter](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/script/interpreter.cpp#L518-L525) define CSV as a NOP for post-Genesis UTXOs. The offline tests compare the exact same output template across era flags. The historical control rejects a sequence of six for an operand of seven. Both post-Genesis and post-Chronicle controls accept it. Even with a sequence of seven the new output's Script accepts a same-block spend, and the same transaction passes with the parent shifted from 1100 to 1106 at an attempted spend height of 1107.

The separate timing model illustrates the limit of an input-relative clock even if one were available. At a two-confirmation depth, a seven-block input delay leaves five complete response slots only when the required material is timely. One additional block of material delay reduces the window to four. With a re-included duty at 1106, preserving the old deadline of 1107 leaves zero slots. Recomputing the deadline to 1113 in the model restores five.

```sh
out=$(mktemp)
PYTHONPATH=src:. uv run --offline --no-project --python 3.14 \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_sequence_window.py "$out"
cmp "$out" projects/poker/reference/active-duty-window/sequence-window.json
```

The `--offline` run uses the cached repository pin. The [fixture receipt](sequence-window.json) contains the three complete transactions, seven chain-gang checks and four model controls. These are BSV era comparisons and a hypothetical timing control. The accepted Poker design requires a BSV-enforced window for any punitive branch.

## Product decision

Preserving the current trust assumptions means carrying the Default blocker into the funded-release acceptance gate. The material ticket provides a conditional path when the ordinary duty is already stable and material acquisition is bounded, with miner cooperation and a 100-block ticket maturity. The demonstrated late-duty case still excludes it as the general per-action clock.

An independently authorized no-fault settlement could preserve safety while changing which omissions cause a penalty. It needs a specified allocation of the disputed pot and an incentive analysis before enabling real buy-ins. An attested clock could supply another evidence source, with a different trust model and reorg guarantees. For example, at six player signers, a five-signature threshold can proceed with one absent player, while five colluding players can already meet that threshold. Requiring all six preserves a single honest veto and lets an absent player prevent the certificate. An observer profile would need its own fault assumption, expiry and finality rule, and product approval.

## 简体中文

已确认拆开待归责和罚没授权。义务对象绑定本手、真实有效出点和可取得的完整材料。只有 BSV 合约能认证实际起点并强制完整响应窗时，罚没路径才可用。旧起点因重组失效时，退回待归责并在新链视图重算。当前动态 Default 保持阻塞，正常结算和合法退出由 #405 先推进。无责终局、未决底池分配和额外的时钟信任假设属于单独的产品决定。
