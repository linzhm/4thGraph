# SPV Token · 按声明模板核验的结算 CPN

采用「Script 核验交易与守恒，递归证明核验来源」的组合锁。以下是待实现的协议规格。先用单资产、每边 1–4 个代币槽、恰好一个当前 V、允许普通聪资金和可选聪找零的 profile。示例中的后继 V 和唯一标记均为本规格的输出。

```text
结算 S
  输入  vin 0  A:0 · 40             输出  vout 0  代币 25
        vin 1  当前 V                     vout 1  可选聪找零
        vin 2  普通聪资金                  vout 2  代币 75
        vin 3  B:1 · 60                   vout 3  后继 V
                                         vout 4  公开声明承诺（不可花）
```

A 和 B 可以是两个独立铸造批次或来自不同结算。省略聪找零时，后面三个位置前移。位置由同一模板描述中的有序列表指定。脚本收到的是结构化字段、槽位以及前序交易的结构化开封。

## 断言伪代码

`D` 含固定版本和锁定规则规定的有序 `vin[]`、`vout[]`。每个 `vin` 行含 `outpoint`、`sequence`、槽类型和该槽的前序开封引用。每个 `vout` 行含槽类型、聪数和构造该锁的参数。`Encode` 严格使用共识序列化，包括整数范围、字节序、长度和完整脚本字节。数组的长度由描述给出并接受 profile 上限检查。位置由数组索引确定。

```text
V_Check(D, preimage, proof, evidence):
  E1 assert AuthenticateActualSpend(preimage, exact ALL|FORKID, no ANYONECANPAY)
     assert D.version == preimage.version && D.locktime == preimage.locktime
     assert ValidCountsAndDistinctOutpoints(D)
     assert exactly one verifier slot and its outpoint == preimage.currentOutpoint

  E2 actualOutputs := [EncodeTxOut(row) for row in D.vout]
     assert SHA256d(concat(EncodeOutpoint(row) for row in D.vin)) == preimage.hashPrevouts
     assert SHA256d(concat(EncodeSequence(row) for row in D.vin)) == preimage.hashSequence
     assert SHA256d(concat(actualOutputs)) == preimage.hashOutputs

  I1 for every row in D.vin:
       p := evidence.producerDescription[row.outpoint.txid]
       assert SHA256d(EncodeSignedTx(p)) == row.outpoint.txid
       assert row.outpoint.vout < length(p.vout)
       prevout := EncodeTxOut(p.vout[row.outpoint.vout])
       assert prevout == EncodeApprovedLockForDeclaredRoleAndValue(row, evidence)
       if row.role == transfer-token:
         parentClaimID := BindParentForNextHop(row.outpoint, p, evidence.parentStatement[row])
     In := token rows and quantities from these verified previous outputs, in vin order

  I2 assert ApprovedVerifierFunding(actual V outpoint, actual V lock, profile)
     assert every verified previous output matches exactly one supported role
     assert native funding rows match the profile's approved native lock types
     # Node also executes every input's own lock. Each token lock separately
     # authenticates the holder and requires this approved actual V spend.

  P1 Out := token state rows indexed by vout, derived from the E2 output list
     effect := (version, locktime, actual V outpoint, hashPrevouts, hashSequence,
                SHA256d(EncodeAllOutputsWithOnlyMarkerPayloadZeroed(D)))
     statement := (profile, asset, issuancePolicy, effect, In, Out)
     assert exactly one marker matches EncodeMarker(ClaimHash(statement))
     assert VerifyOrigin(profile.fixedVK, statement, proof)

  O1 assert each actual output matches exactly one allowed role, full lock and carrier-value rule
     assert the successor V is unique and has the prescribed lock and next state
     assert any native change meets the chosen rule, and applies no token amount

  C1 assert all quantities and totals within range
     assert sum(In.qty) == sum(Out.qty)

  N1 node asserts all input scripts passed and all referenced UTXOs are spendable
     atomically spend actual inputs and create actual outputs
```

`AuthenticateActualSpend` 需要已批准的原像认证构造和节点的 `CHECKSIG` 交易上下文。`ALL|FORKID` 承诺全部有序 outpoint、sequence 和 TxOut 列表。三个哈希分别对规范拼接计算，计数由列表开封确定。输入用固定宽度 outpoint/sequence，输出用带长度的规范 TxOut，因此在哈希抗碰撞假设下，漏一个、加一个、换序或改字节都会校验失败。前序开封可提供旧的解锁脚本原字节作为不透明字段，由完整序列化及 `txid` 覆盖。允许互不相同的 `txid`，也允许同一 `txid` 的不同 `vout` 共用开封。重复的完整 outpoint 拒绝。每个 token lock 钉住获准 V 身份及本次实际花费的 V outpoint。不同父交易的代币可以用同一 profile 的获准 V 合并。[BSV 签名哈希源码](https://raw.githubusercontent.com/bitcoin-sv/bitcoin-sv/master/src/script/interpreter.cpp)

`In` 每项包含 `vin、txid:vout、asset、issuancePolicy、qty、state、parentClaimID`。`Out` 每项包含 `vout、asset、issuancePolicy、qty、state`。两侧共用规范编码。`ClaimHash` 是 Script 和递归电路都能对同一声明计算的承诺；原型可以用显式公开字段检查接口，再测紧凑协议。`effect` 的每个分量必须真的进入证明约束，验证器还必须用 Script 推导的声明验真。只把 `effect` 写入旁路元数据无法阻止旧证搬用。

递归见证对 `In` 的每个实际槽提供一个对应来源。发行分支验证在获准的发行锚点与政策下、绑定这一个真实 outpoint 的授权。发行额度/券的单次消费由发行政策强制执行。转移分支递归验父证明，匹配 `parentClaimID`，再按真实 `vout` 匹配父公开声明里的输出资产、状态和金额。父声明与父交易的对应关系由下述交接断言核验。两条腿可以共享祖先。冲突花费由同一个有效 BSV UTXO 视图排除。

真实输出哈希始终覆盖标记的真实值。证明声明只使用标记载荷清零后的输出哈希，并在验真时绑定回唯一标记。当前最终 `txid` 与本笔解锁数据不进入声明，因此可把证明放在当前 V 的解锁数据里并在组装完成后计算 `txid`。

```text
H1 BindParentForNextHop(actualPrevout, parentDescription, parentStatement):
     assert SHA256d(EncodeSignedTx(parentDescription)) == actualPrevout.txid
     assert exact output at actualPrevout.vout matches the selected token state
     assert parentStatement.effect == RebuildEffectWithOnlyMarkerPayloadZeroed(parentDescription)
     assert exact parent marker == EncodeMarker(ClaimHash(parentStatement))
     assert parentDescription spends an actual approved V outpoint with the approved lock
     assert the producer was accepted with that enforcing path under the valid-chain assumption,
            or authenticate separate evidence of that execution
     return parentClaimID and the opening for this exact txid:vout
```

H1 的开封给下一笔 `I1/P1` 使用。父标记、输出模板和 Merkle 包含各自只能提供其定义的事实。这个模式依赖 BSV 有效交易执行。只凭递归证明便可验证签后 outpoint 的模式需要另外证明签后绑定和执行关系。交易在链包含及输出现在未花分别跟踪。

## CPN 的库所、变迁和弧

```mermaid
flowchart TD
    D((模板描述与见证)) --> E[E1/E2 · 认证当前交易及完整模板]
    E --> L((已认证的有序输入输出)) --> I[I1/I2 · 逐槽核验前序输出和实际 V]
    P0((父证明与开封)) -.-> I
    I --> T((已核验的输入槽)) --> P[P1 · 验来源和当前声明]
    P0 -.-> P
    P --> G((来源通过)) --> O[O1/C1 · 完整输出和守恒]
    O --> R((本笔规则通过)) --> N[N1 · 节点原子结算 S]
    U((A:0 · 当前 V · 聪资金 · B:1)) --> N
    N --> V((新代币 · 可选聪找零 · 后继 V))
    N --> X((已批准执行与标记))
    V -. 读指定 vout .-> H[H1 · 绑定签后 outpoint]
    X -.-> H
    H --> Y((可交给下一笔的来源开封))
```

颜色区分 `UTXO(outpoint, sats, fullLock)`、`Candidate(profile, D)`、`Judgment(effect, assertionID)` 和 `Handover(txid, vout, state, claimID)`。每个逻辑变迁的输出只能喂给相同 `effect` 的后续检查。前三个检查与守恒变迁是同一次结算 Script 执行的逻辑段。只有 N1 消费实际 UTXO，H1 对选中输出是读弧。可以把相同门控用在联合证明与「Script 认证交易、证明验业务」方案，分别移动交易绑定、输出与守恒的断言执行位置。

## 可复验范围

`with-change.cpn.json` 和 `without-change.cpn.json` 是可导入的 4thGraph 有限样例。每份只有一个候选，检查通过结果用分槽库所表示，不会把不同候选的证据拼起来。`check.py` 用固定 CLI 做 token-count 可达性，负例按预期失败门撤掉前提；CLI 内未执行模板断言、Script 或证明。`results.json` 记录是否可结算及交接。配套的旧 VM 实测只覆盖输出模板与 Forth 守恒组合及另一个父输出选择片段。本规格的完整重建、模板描述换序、父声明递归、后继 V 与标记联动仍待端到端节点验证。

```sh
python3 -B check.py "$FOURTHGRAPH"
```

[固定 4thGraph 源码](https://github.com/linzhm/4thGraph/tree/e3fad76214d1587f69ef56969ec4a8dae5606716) · [VM 实测回执](/workspace/4thGraph-spv-bls381-cardano-repeat/projects/spv-token/research/phase1-provenance/lanes/bls381-cardano-repeat/validation/output-shape.json)
