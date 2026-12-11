# Poker WASM 宿主接口 v1

[English](poker-v1.en.md) · [合约范围](spec.zh-CN.md) · [#405](https://github.com/linzhm/4thGraph/issues/405)

[Poker Forth 模块](../forth/poker-v1.fth)沿用 `4thgraph.forth-wasm-package/1` ABI。把 `projects/poker/host` 加入 `PYTHONPATH` 后，从[独立宿主](../host/poker_v1.py)导入 `PokerContractV1`。`PokerContractV1(package, seats, *, manifest_sha256=None)` 按当手 2–6 席打开产物目录，用于构造开局状态并绑定已认证的公开桌面材料。

```python
from poker_v1 import PokerContractV1

contract = PokerContractV1(package, seats, manifest_sha256=expected_sha256)
opening_state = contract.initial_state(hand_id)
poker = contract.bind(table)
```

`initial_state(hand_id)` 接收已核验的 32 字节手牌 ID，由 Forth 返回开局状态。`bind(table)` 返回按指定人数配置的 `PokerV1` 会话。`Table` 保存已核验的手牌 ID、牌局条款、牌堆承诺、当手有序公钥、规范牌编码、指定密文和收款脚本。使用经核验的 Activate 已承诺的 Forth 现金桌构件。应用负责认证桌面材料并提供已确认的链观察。宿主管理 `abi.json`、内存地址、状态编码和动作请求。现有调用仍可使用 `PokerV1(package, table)` 和 `initial_state(package, seats, hand_id)`。

## 固定编译产物

`PokerContractV1` 根据清单核对 `contract.wasm` 和 `abi.json` 的长度与 SHA-256 摘要，再检查运行时导出 `poker-contract-id` 和 `poker-version` 分别返回 `0x504f4b52` 和 `1`。如需认证指定产物，将可信的 `manifest.json` 原始字节的 SHA-256 摘要传给 `manifest_sha256`。

按[固定编译产物的命令](poker-v1.en.md#pin-the-compiler-package)从仓库根目录运行。使用可信构建产物计算摘要，通过核验邀请时使用的已认证渠道交换摘要。自动启动时，将 `--poker-manifest-sha256 "$pin"` 传给 `run.py`。交互牌局中，每席运行 `demo.py join` 或 `demo.py direct` 时都带同一摘要。各席核对本地产物，并在出资前确认桌面邀请中的 `4thgraph.poker`、版本 `1` 和相同的清单摘要。各席签名的手牌注册绑定该桌面 ID。省略选项时沿用既有邀请格式。使用 `--paired-windows` 时，单独构建[双位窗口产物](../forth/poker-v1-paired-windows.fth)，并使用该产物的清单摘要。

[双人及六人对照命令](poker-v1.en.md#pin-the-compiler-package)让每席用新旧入口处理同一组观察，比较候选字节、签名要求、后继或付款和 Script 实际回执。`--legacy-package PATH` 可指定冻结的旧产物。对照双位窗口时，两侧都使用对应的双位窗口包，并传入 `--paired-windows`。

## 按已核验的链观察调用

`Outpoint.txid` 使用交易线序，`Outpoint.text()` 输出常见的 `txid:vout`。每一步由应用传入实际选定的交易和出点。

| 操作 | 输入与结果 |
| --- | --- |
| `observe` | 将实际交易和已选游戏出点解码为 `ObservedGame` 及其 `HandState`。调用端从本地链观察选择当前已核验输出。 |
| `legal_actions` | 根据当前观察和请求出点返回合法动作、行动席、完整加注区间和可公开牌位。v1 支持翻牌前 `RaiseTo`、`Call`，翻牌后 `Check`，以及开牌和结算。 |
| `release_board` | 根据当前观察、请求出点、牌位和本席的 `LocalBoardCache` 返回单份 `Share`。缓存绑定手牌、牌堆和席位，保存本席五份原始证明，留在本席进程。 |
| `prepare_proofs` | 根据当前观察、请求出点和独立资金交易构造 Turn、River 或 Showdown 的证明资金候选。后续游戏动作使用已核验的实际父交易。翻牌前的最后一次 Call 直接创建 Flop 的同父证明输出。 |
| `build_candidate` | 提供当前观察、请求出点、`Action`、实际费用父交易，以及所需份额与证明父交易，返回待签 BSV 字节、签名要求、预期后继状态或付款，以及证明输入可用的已公开开牌材料。Forth 核验各份 DLEQ 证明、解出牌面并构造交易。 |
| `verify_completed` | 将完整交易与本地构造的 `Candidate` 比对，传入实际父交易及创建高度、花费高度和激活高度。宿主比对见证之外的全部字节，再用现有 chain-gang 核验各输入。结果带有签后 txid 和预期后继出点或付款。观察器选定该后继后才推进链观察。 |

`SigningRequirement` 包含输入、出点、签名角色和适用席位，以及精确的 `ALL|FORKID` 预映像与摘要。钱包签署该摘要，应用组装输入见证。`Share` 带手牌、牌堆、请求所指的实际出点、牌位及发送席。原始证明绑定 #404 手牌及牌堆上下文和指定密文。点对点通道需认证消息外层，每次放行都传入当前本地观察。签名密钥、洗牌私密材料和未公开牌面留在各自席位进程。重组不能撤回已经传出的份额。

`PokerError.code` 区分非法动作 `illegal_action`、过早放行 `early_reveal`、旧出点 `stale_outpoint`、材料不符 `invalid_material`、状态不符 `invalid_state`、候选不符 `candidate_mismatch`、Script 拒绝 `script_rejected` 和宿主失败 `host_failure`。模块损坏、WASM 陷阱或 Script 验证器不可用归为宿主失败。成功核验表示该组高度下 Script 接受。点对点消息、交易广播和链上选择由应用负责。节点接纳单独验收。

可配置客户端在每个 WASM 实例中绑定当手人数，并从 Forth 获取开局状态。旧导出保留六席默认值。同一组游戏入口根据桌面实际席位构造证明资金交易和付款。[可配置直连回放](../peer/README.md)

## 复现 #405 首轮验收

从仓库根目录运行[复现命令](poker-v1.en.md#reproduce-the-first-405-gate)。[回放驱动](../reference/check_poker_v1.py)使用六个本地放行实例和独立宿主。它从归档交易图选取实际输入，用 Rust 夹具准备同一测试牌堆，通过宿主接口逐笔核对待签交易、签名摘要和公开开牌材料，再验证完整交易对其实际父交易的花费。回放逐字节匹配 48 笔候选（普通过牌 31 笔、全下 17 笔），核验含 Fund 和 Activate 在内的 50 笔完整花费，并验证 629 个预期拒绝。[宿主回执](../versions/tx-actions-v1/poker-host-v1.json)记录编译器、WASM、Script 验证器和两条路径的终局出点。[原生回执](../versions/tx-actions-v1/live-showdown.json)和[原始交易归档](../versions/tx-actions-v1/live-showdown.raw.json.gz)记录各输入的高度、金额及锁定脚本。

源码以 [Draft PR #422 的 `0d550134`](https://github.com/linzhm/4thGraph/tree/0d55013456b6c9c2be63e98be30482f38ac318a8)为底。[放行闸门](../forth/board-release-exp.fth)取自 [`a115050f`](https://github.com/linzhm/4thGraph/commit/a115050fa4116e816f534d317b885d82301d3dca)。两份源码从 [`fa2ff711`](https://github.com/linzhm/4thGraph/commit/fa2ff71167c374df8a396a3120a880c3c1050038)分叉。回放在离线夹具中覆盖带资金的普通过牌和全下分支。

## 交接 #406

复用上述类型接口和归档回放作为回归入口。#406 客户端在独立席位进程中调用同一组 Poker v1 操作。各席认证对端、核验洗牌和私发消息，提供本席已确认的观察，并在获准阶段放行材料。直连回放核对各席选定的终局出点和有序付款。[可配置直连回放](../peer/README.md) · [#406](https://github.com/linzhm/4thGraph/issues/406)
