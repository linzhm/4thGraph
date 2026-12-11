# Poker 私密房间与 BSV Testnet 验收

[English](testnet-room.en.md)

`room-create` 和 `room-join` 供 2–6 席确认同一份 Testnet 房间方案。各席通过现有私网直连，用本地 WASM 包核对合约版本和构建摘要。房间采用双位窗口证明配置，每席测试买入 10,000 sat、保证金 250,000 sat。两项金额用于确认条款，本轮入口到全席确认即退出，尚未出资、发牌或提交交易。[Poker v1 宿主接口](poker-v1.zh-CN.md)

## 创建与加入房间

各席用同一源码构建加密 worker 和双位窗口 WASM。连接前，客户端检查本地 worker 是否支持 Testnet 注册 v1。`checkpoint_height` 和 `checkpoint_hash` 使用参与者独立核验的 BSV Testnet 区块，高度须达到 Genesis 升级的 1,344,302。`private_listener` 填本席已有的私网 `IPv4:端口`。创建者将方案文件交给邀请中的各席。[BSV 激活参数](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/chainparams.cpp#L16-L23) · [Demo 构建](../peer/README.md#play-a-hand-in-two-terminals)

```sh
. workspace/poker-demo/venv/bin/activate
package=workspace/poker-demo/wasm-paired
crypto=workspace/poker-demo/target/release/poker-peer-crypto
4thg build projects/poker/forth/poker-v1-paired-windows.fth --kind wasm --output "$package"
manifest_pin=$(python3 -c 'from hashlib import sha256; from pathlib import Path; import sys; print(sha256(Path(sys.argv[1]).read_bytes()).hexdigest())' "$package/manifest.json")

# 创建者执行一次。双人房间的席号为 0 和 1。
python3 projects/poker/peer/demo.py room-create room.json --seats 2 \
  --checkpoint-height "$checkpoint_height" --checkpoint-hash "$checkpoint_hash" \
  --poker-manifest-sha256 "$manifest_pin"

# 每席执行，将 seat 设置为本席编号。
python3 projects/poker/peer/demo.py room-join "$local_table_dir" "$seat" "$crypto" "$package" \
  --room room.json --listen "$private_listener"
```

每席用全新的本地目录。按提示交换邀请 JSON，并通过能确认对方身份的渠道核对对端终端上的地址、公钥及证书指纹。比对各端显示的确认摘要，然后每席在自己的终端输入 `confirm <SHA256>`。成功时终端显示 `Room confirmed by all … seats | Testnet hand pending`，本席的 `seat-<seat>.jsonl` 记录 `room_confirmed`，`<local-table-dir>/seat-<seat>/room-ready.json` 留下本次确认记录。进程退出后 TLS 连接随之关闭。以后开始带资牌局时，各席须确认当次房间承诺和实际出资。邀请与方案只在参与者间交换，私钥和节点凭据保存在各自环境。[私网邀请操作](../peer/README.md#exchange-invitations-on-a-private-network)

房码用于识别方案。各席的身份由独立核对过的邀请公钥及证书指纹认证。

## 验收关卡

| 阶段 | 通过时应留下的证据 |
| --- | --- |
| 房间确认 | 各席核对身份和同一网络、检查点、席位、固定金额、合约版本及清单摘要。各席记录同一确认摘要。 |
| 节点就绪 | 在获准的 BSV Testnet 接口核验网络、创世块、已约定检查点及同步状态。确认接口能读实际资金出点和交易原件，并核对适用费用、大小和验证时间约束。 |
| 提交 | 使用实际 Testnet 测试 UTXO，按父子顺序提交各席已核对的完整交易。提交返回的 txid 与本地计算一致。 |
| 内存池接纳 | 独立查询确认交易出现在目标节点内存池。记录阶段、txid 和节点拒绝原因。若查询时已经入块，记录区块证据。 |
| 区块确认 | 确认交易所在区块仍在活动链，并达到事先约定的确认深度。用从节点取得的交易原件重新计算 txid，核对实际父出点。 |
| 整手及付款 | 各席从确认的 Fund 开始验证洗牌、私发、逐街和摊牌，独立核对同一个终局交易以及有序收款脚本和聪数。链上结算原件与各席结果一致。 |

## Testnet 节点对照

Bitcoin SV v1.2.3 中，`-testnet` 对应 RPC 返回的 `chain: "test"`。`getblockhash(0)` 应返回 `000000000933ea01ad0ee984209779baaec3ced90fa3f408719526f8d77f4943`。创世哈希可能被其他链共享，在实际接口还要用 `getblockhash(高度)` 核对约定的 BSV 检查点。结合 `getblockchaininfo` 的 `blocks`、`headers` 和 `verificationprogress` 核对同步状态。运行状态以验收当时的回执为准。[网络选择](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/util.cpp#L424-L447) · [Testnet 创世块](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/chainparams.cpp#L1347-L1356) · [区块和同步 RPC](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/blockchain.cpp#L2253-L2312)

`gettxout` 查询具体未花费输出。`getrawtransaction(txid, true)` 在可查询时给出原始交易及确认字段，查找已花费的链上父交易通常需要 `txindex`，或使用已知区块从节点取得原件。`sendrawtransaction` 提交原始签后交易。`getmempoolentry` 或 `getrawmempool` 反映查询节点的当前内存池。用 `getblock` 或 `gettxoutproof` 核对区块包含关系，再用 `getblockhash(高度)` 核对活动链。`verifyscript` 给出指定上下文的 Script 核验结果。所选接口可能只开放其中部分能力。[输出、内存池和区块 RPC](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/blockchain.cpp#L3551-L3584) · [原始交易和证明 RPC](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/rawtransaction.cpp#L2441-L2459) · [Script 核验 RPC](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/misc.cpp#L479-L493)

费用及限制由节点和矿工策略决定。`getmempoolinfo` 的 `mempoolminfee` 和 `getnetworkinfo` 的 `relayfee` 是节点观测值。接口支持时，读取 `getsettings` 的 `minminingtxfee`、`maxtxsizepolicy`、`maxscriptsizepolicy`、`maxstackmemoryusagepolicy` 和验证耗时上限。费用按实际父输出总值减实际交易输出总值核对，脚本和交易上限按序列化字节检查。公开 Testnet 的确认取决于该链出块。[内存池费率](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/blockchain.cpp#L2473-L2509) · [中继费率](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/net.cpp#L597-L619) · [节点策略](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/misc.cpp#L1051-L1147)

各席将各自获准的 RPC 函数传给 `TestnetChain`，以核对网络、创世块和约定检查点。`unspent` 比对实际已确认的未花费父输出。`script_context` 将实际父交易高度和选定激活高度交给原生 Script 核验。`node_status` 读取同步状态和节点策略，`preflight` 核对实际手续费、已批准的费用额度和大小上限。`submit`、`mempool_entry` 和 `confirm` 分别记录提交、节点内存池接纳和活动链入块。`confirm_payouts` 逐项比对有序结算输出，包含公开承诺。调用方跟踪约定的确认深度。房间命令只确认方案记载的检查点。[Testnet 适配器](../peer/testnet_chain.py)

## 从房间确认到带资整手

离线 Demo 的 `FixtureChain` 生成合成出资和费用父交易，并用席间确认推进模拟高度。Testnet 的 `testnet_fund_candidate` 接收各席按顺序提供并拥有的已确认测试 UTXO，以及明确批准的 Fund 和 Activate 费用。`testnet_activate_candidate` 将已签名并确认的 Fund 与商定草稿比对，使用真实 Fund 出点。两者返回未签草稿和签名前像。Activate 保留每席 260,000 sat。带资客户端还需要各席签名，并为各动作和证明准备交易提供独立已确认的费用输入。证明输出继续按合约使用 1,000 sat。[离线与 Testnet 出资准备](../peer/funded.py) · [交易候选与验证](../host/poker_v1.py)

加密 worker 的 `register` 可接收房间方案中的 `network` 对象，供带资接线复用。真正开牌要把当次房间承诺和已确认的 Fund 出点绑定到一手。`room-ready.json` 只用于查验房间确认记录。首次节点拒绝时，记录对应交易、节点错误和已确认的前序。玩家之间的连接继续走私网，获准提交至公开 Testnet 的交易按链上规则传播。[注册与手牌绑定](../peer/src/main.rs)

房间确认属于本地直连验收。公开 Testnet 节点与带资整手仍待实测，原有 Regtest 与离线回放记录是独立证据。[离线 Demo](../peer/README.md) · [归档 E02 Regtest](../versions/e02-forth-regtest/README.md)

## 复跑本地准备检查

使用上文构建的加密 worker 和双位窗口 WASM。房间检查用合成检查点逐一启动二至六席回环连接，并检查拒绝确认、检查点不一致、合约版本不支持及连接缺失。适配器单测注入合成 RPC 响应。

```sh
python3 projects/poker/peer/check_room.py workspace/poker-room-check "$crypto" "$package"
PYTHONPATH=src:. python3 -m unittest tests.test_poker_testnet_chain tests.test_poker_testnet_setup
```
