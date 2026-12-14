# 从名称到可核验地址

[English](architecture.md) · [源码预览](README.zh-CN.md)

Lease 承诺 Zone 根。即使不信任发送记录的服务，读取方也能校验答复。结果仅适用于指定名称、记录类型和链视图。对端身份需要单独认证。

## 每笔 UTXO 合约约束自己的转移

Namespace 不在链上维护一张汇总所有名称、报价和持有人的全局表。每个被花费的 UTXO 用自己的锁约束本次交易。竞价的 0、1 两个槽共同约束同一笔 BID 或 SETTLE。加价后下一笔交易须消费新的一对出点。节点负责保证同一出点只消费一次。解析器可以重建历史，CLI 可以准备输出，两者都无权绕过合约。相对确认高度的期限还需要这些局部断言之外的依据。

[竞价对定向复验](../reference/check_v11_pair.py) 直接读取 6,400 sat 的归档 OPEN。两份 Script 都接受 6,800，拒绝 6,799、改付补偿或前缀分润、新旧槽混用和向旧赢家交割。完整旧 SETTLE 单独验旧锁仍通过，夹具视图拒绝已消费的槽。BID 后门槛仍为 114。SETTLE 强制 nLockTime 113 和非最终序列，按区块高度最终性最早可在 114 块收录。BID 要求零锁时。两者均未读取最近确认高度 H，无法强制随 H 滚动的 H+4 交割下界。未运行节点或核验实际确认。

按 BSV Node v1.2.3 的 validation.cpp 第 208–226 行 IsFinalTx，区块高度锁要求 nLockTime < nBlockHeight，全 final 输入可跳过锁。若上一笔有效报价已认证在 H 确认，最早 H+4 交割需锁时 H+3 且至少一个输入非 final。示例 H=110 仅解释固定 113，未认证。输出断言不读取块高，锁时无法限制 BID 最晚收录块。

## 从部署根到终止域名

[#378](https://github.com/linzhm/4thGraph/issues/378) 描述业务规则，[#486](https://github.com/linzhm/4thGraph/issues/486) 讨论独立来源验证。下文分开说明目标与本地实验。公开部署还需通过 [#433](https://github.com/linzhm/4thGraph/issues/433)。

**公共控制与所有权分离。** 在选定的部署根和版本下，`money` 是任何人都能继续扩展的公共前缀，没有独占持有人。`money.` 的点表示终止，只有其 Lease NFT 持有人能按合约配置 Zone 和转让。它对应客户端的 `money.yes`。持有它不会获得 `g` 槽的控制权，也不能阻止 `moneygod.` 发行。字符前缀关系不授予 Zone 委派。控制节点、可开拍的 Free、拍卖状态和已交付的 Lease 各有自己的用途。

**发行唯一性。** 目标模型把每个独立字符槽和终止槽表示成 UTXO。发行方从真实父出点 `txid:vout` 出发，先确定父输出来自获准的根和规则，再按该版本的槽映射确定所选字符或终止符，计算并断言规范全名。单独的输出索引没有这个含义。共识保证同一出点只能消费一次。合约断言交易只能产生允许的后继、不可再造同槽及不可复制终止权。无需另设已发行表或在脚本内重复节点的双花检查。

现有五字符 Path 使用父状态中的字符掩码。它按实际父输入、旧掩码和字符序号构造新的父控制和子控制。达到最短长度且末位合法时，0 号是 Free，1 号是父后继，2 号是子控制。没有 Free 时仅有 0、1 两个控制输出。这些是**角色槽**，不能单看 vout 读字符。在 [v9 交易记录](../docs/offline-path-open-v9.json) 中，OPEN 花掉 y:0，g 使用 y:2，g:1 继续保留 money 的公共控制。v10 仍使用这个结构，未实现所有字符独立并行消费。

## NFT 身份、交易断言和授权

锁内可直接读取不可变的部署根标识、规范完整终止名及发行轮次。持有人、Zone 承诺和租期额度是受操作约束的可变状态。发行时锁定身份，此后每次从真实输入断言指定后继的数量、顺序、金额、锁和状态。普通操作沿用同一身份，无需逐笔重新遍历前缀树。新轮次需要新的发行依据。独立验证人要证明某个实际出点合法时，仍须把该出点和它的身份、状态一起绑定到选定部署根。目标是让调用方用紧凑证据验证，无需携带整段历史。

| 操作 | 必须满足的断言 |
| --- | --- |
| EXPAND、OPEN | 只能推进指定槽。OPEN 消费该终止名的 Free，绑定首报、报价人、Zone 和轮次，禁止直接绕过拍卖。 |
| BID、SETTLE | BID 消费最新状态并更新领先者。SETTLE 消费当前拍卖状态，唯一新 Lease 承接同名、同根、同轮次和承诺赢家。 |
| UPDATE、RENEW | UPDATE 仅替换授权的 Zone 根。RENEW 保留持有人和 Zone，增加获准一期并支付占用费。 |
| TRANSFER | 当前持有人授权，指定新持有人，保留 Zone，增加 52,500 块。免成交价与成交分润，占用费独立。 |
| LIST、CANCEL | 持有人花费 Lease 授权挂牌和价格。仅一口价挂牌可签名撤回，原样恢复 Lease，和买断争用同一挂牌。 |
| CLAIM | 单笔消费一份分润和匹配的当前有效 Lease，经持有人授权，向其付款并逐字节续出唯一 Lease。出点变更，持有人、Zone、期限和身份均不变。 |

断言可以采用 PUSHTX、认证签名前像配合断言或等价机制。当前 Forth 使用 PELS 绑定交易摘要，这是实现选择。前像证明本次交易上下文，不能单独证明输入祖先合法。4thGraph 客户端冻结模板、核对费用和收款，支持的路径用 WASM 构造见证，签署授权由相应持有人或出资方提供。

## 市场与单份分润

5 字符及以上公开首发采用零底价拍卖，免首期占用费，首报仍为合法正金额。持有人可选拍卖、一口价或两者并存。挂牌不续费，首笔有效有偿报价或直接买断承诺一期并支付占用费。竞拍赢家的新一期从 SETTLE 确认起算。后续加价和交割不再续收。加价下限为 `Q + ceil(Q/16)`。二级有偿成交时根和各合格上游终止名各按 1/64 分配，累计按同一项补差，卖家收净额，前任仅收回应退报价。买断和普通交割消费同一最新状态。网站可发现出点，双方经 P2P 交换材料，市场无托管和决定成交权。

[v10 单份实验](../docs/offline-claim-v10.json) 只特化 `money.` 与 `moneygod.`。其他路径沿用 v9 夹具。Path 根据实际生成的字符状态断言完整 Free 哈希。SETTLE 使用选定代码交付 Lease。角色 03 的 129 字节状态保留轮次、持有人、Zone、额度和 Free 承诺。分隔符后的首个数据推入包含既有 32 字节部署域及带点名称，后继原样复制代码。部署域承诺链和部署参数，真实根交易出点单列，两个值不可互换。

* `moneygod.` 的 6,400 sat OPEN 必须在输出 7 放入 100 sat 分润锁。该指定槽属于 `money.`，其他槽沿用固定测试分配。先发生付款，再转让 `money.`，由新持有人领取。没有合领或无人领取回收规则。
* CLAIM 按顺序花费 Lease:0、分润:7 和费用输入。两份合约都核对 ForkID ALL 前像的输入集合与输出承诺。分润锁以实际前驱交易的双 SHA-256 和索引 0 重建第一个出点，结合自身出点和费用出点核对 hashPrevouts。它解析前驱的首个输出，校验金额、角色、脚本边界及命名代码哈希。Lease 锁核对持有人签名。两者通过 hashOutputs 固定原样 Lease 和持有人 100 sat 收款。解析仅支持本夹具的前驱编码。
* 错域、错名、错索引和替换前驱由 Script 拒绝。复制真锁至伪造交易可通过分润脚本的局部检查。隔离测试用固定收据核对预期出点和轮次，用假设高度判断有效期，用本地消费视图演示争用。它没有证明真实来源、确认时序、当前未花费或动态资格。不能据此发布可用分润锁。

### #486 与领取输入的绑定

[未压缩关系检查](../reference/claim_lineage.py) 在宿主上重放 14 笔原始交易。它从本地选定的 v10 根和代码出发，核对 8 次扩展、两组 OPEN 与 SETTLE、一次 TRANSFER。重放按真实输入定位前驱，重构输出并执行对应 Script。它将推导出的 Lease:0 和分润:7 分别与 CLAIM 的输入 0 和 1 比较，并核对原样续出的 Lease。输出的根出点、部署域、规范终止名、轮次、Lease 出点、完整序列化 Lease 输出的 SHA-256 和分润出点是可核对的关系结果，没有独立证明效力。历史收据不参与推导。CLI 另做固定测试快照限制。

[v10 关系向量](../reference/fixtures/claim-v10/) 的两个 JSON 文件去掉末尾换行后即预期公开字节。ASCII JSON 键排序、无空白，十六进制小写，出点用 [显示顺序 txid, 整数 vout]。对含金额、CompactSize 和全锁的序列化 TxOut 做一次 SHA-256。绑定配置根出点、部署域、含句点的规范名、轮次、实际输入 0 的出点和状态哈希。首次 SETTLE 得到 initial_credits 52,500，endpoint_credits 在首次交割时为 52,500，授权转让后为 105,000。两者是区块额度，无法提供链时。

见证 history.hex.gz 解压后每行一笔原始十六进制交易。按一开始计数，根为第 1 笔，m 到 money 为 2–6，money. 开拍和交割为 7–8，g/o/d 为 9–11，moneygod. 开拍和交割为 12–13。issued.json 取前 13 笔，transferred.json 另含第 14 笔 TRANSFER。使用原输入见证和已编译的夹具规则。claim.hex.gz 单列最终消费上下文，早期消费候选由测试重构。要求公开字节与回放投影完全相同且满足上述输入输出绑定。[向量测试](../reference/check_claim_statement.py) 只验历史关系，领取授权、收录、未花费和有效期另验。

反例中把完整真锁复制到无关前驱的交易，再按复制品生成领取交易。两份 CLAIM Script 单独执行都通过。真实历史导出的出点与复制品不符，同时替换历史末端也因前驱断开而失败。截断转让记录时旧 Lease 仍是那段历史的合法末端，说明来源与当前可花费性必须分开核验。

已有 [YNSDIR08](../resolver/fourthgraph/lineage_snark/recursive_bid/src/direct_namespace_fixed_delivery.rs) 使用另一套固定交付策略，20 个区块额度，首次 SETTLE 后封存。它没有 v10 具名路径和转让后继关系。最小缺口是该关系的可验证延续，以及在分润锁中把经验证的公开输入同实际 Lease 输入、对应状态和目标身份相等绑定。当前未接入压缩证明，不能用宿主重放结果替代合约验证。

### 一个 Lease 批量领取两份指定分润（#486 隔离验证）

在 v10 夹具环境运行 `python reference/check_batch_claim.py`。独立编译域改变根和后继 ID，复用 14 笔关系和声明结构，旧锁保持原样。第一份来自 6,400 sat OPEN 的输出 7，第二份由独立合成交易在输出 0 向同锁注入 100 sat。只有第一份有拍卖来源。赞助输入承担夹具的 5,000 sat 费用。

[每份分润锁](../forth/batch-share-eleven.fth) 认证 ForkID ALL，哈希完整 Lease 父交易得到输入 0 出点，校验第 0 输出结构及具名代码哈希，并确认自己位于输入 1 或 2。每份按 Lease、A、B、赞助的顺序重建 hashPrevouts，独立核对 hashOutputs 恰好覆盖原样 Lease 与付给当前持有人的 200 sat P2PKH。[Lease 动作 09](../forth/batch-eleven.fth) 绑定相同承诺并验持有人授权。其他 Lease 动作只允许两输入。本例不允许找零。Script 不能读取其他输入的解锁见证，独立标记或找零本身无法证明验真已执行。全量仅指本笔选择的两份，未覆盖任意金额、数量、钱包输入格式或全链发现。

计划只在动作 09 成功前验一次合法延续证明。须独立固定获准根，将公开声明与认证的当前出点、完整状态、身份和期限逐项绑定，并让所有分润锁固定含该验证器的代码。逐份验真会重复计算。当前每份仍重复携带 Lease 父交易，正例只在宿主回放一次。同锁假 NFT 通过三个局部 Script，回放拒绝。尚无原生证明、到期或未花费检查。连续领取还需让证明关系支持 CLAIM 后继。

## 4thGraph 共同接口与能力合同（#486）

[能力合同](https://github.com/linzhm/4thGraph/issues/486)规定一次领取的职责交接。调用方只处理部署配置、交易、规范声明、见证和证明包。后端在已选配置内处理递归、曲线和编码。表中动作是能力名，沿用现有本地入口与 [project-contract ABI](../../../src/fourthgraph/workflow/project_contract.py)，不增加服务、注册中心或每条路线的业务 API。

| 责任方与能力 | 输入和交付物 | 实现与不可用条件 |
| --- | --- | --- |
| Namespace 读取 Lease | 实际父交易、指定出点及部署配置 → 可读名字、轮次、持有人、Zone、期限和 191 字节声明 | [identity](../reference/namespace_project/single_claim.py) 与 [lease_state](../reference/namespace_project/direct_fixed_lease.py) 读取锁。[lineage_bytes](../reference/claim_abi.py) 编码 YNSLIN01。获准根及首期额度来自发行上下文。仅有 NFT 可读名，缺上下文不能给出已认证声明。 |
| 交易构造器准备见证 | 首次交割用八笔真实前驱。续证用原交割交易、授权变更和上一个已认证端点 → 交易见证及预期声明 | [read](../reference/claim_v11_fixture.py) 读归档， [issuance](../reference/claim_lineage.py) 推导 BASE， [continue_transfer](../reference/check_claim_continuation.py) 条件推导后继。settle.bin 与 endpoint.bin 是预期字节。续证需要上份证明，且其端点须等于新交易实际消费的出点。 |
| 证明后端出证或续证 | 固定配置、声明、见证及适用的上份证明 → 绑定同一声明的证明包 | 缺完整 BASE 或续证实现时返回不可用且无证明。外层封装只在配置要求时执行，须验证内层且保留相同规范字节。直接证明路线自行覆盖完整关系。 |
| 部署方固定制品 | 关系版本、编码、认可的程序与预处理承诺或验证密钥、验证代码和锁 → 受认可的清单摘要、Script 与 WASM | [claim_profiles](../reference/claim_profiles.py) 的 PINS 固定候选描述，rebuild 仅重建 Lease 模板。[require_native](../reference/claim_abi.py) 没有已批准组合。证明包无权选择根、验证器或降级。新锁需对应新发行。 |
| 构造器与持有人准备及组装 | 一个实际 NFT、两份指定同名分润、证明、持有人收款目标和赞助输入 → 冻结的未签交易、待签摘要 → 完整交易 | [批量夹具](../reference/check_batch_claim.py) 已有真实交易和局部 Script。[现有 WASM](../contract/direct-lease/main.go) 没有带证明的 CLAIM 路径。缺路径或授权时停止组装。 |
| 独立复验方 | 同一材料、制品、正反例 → 分层结果 | [共用检查](../reference/check_claim_profiles.py) 比较编码和构造。归档回放、宿主验真、原生 Script、节点验收分别报告。节点处理双花，时效需独立可信链时。 |

### 最小接线与失败语义

1. 部署方从可信配置选定制品摘要。构造器按实际父交易调用 recognize，用同一未签交易逐输入调用 ProjectContract.prepare（WASM prepare_spend）。证明的终点是转让后的 Lease 输入，领取交易 ID 不进入声明。
2. 待补一条统一出证能力和一个受认可的 CLAIM 路径。路径清单须定义证明与持有人授权的次序、编码和长度，以及分润输入所需父交易材料。通过 build_script_sig 传入对应 authorizations，按输入装入返回的解锁脚本，复验整笔。现有单签 spend 不能直接代替多输入组装。无需为每个后端增加导出。
3. NFT 动作 09 必须强制一次证明验证。两份分润各自核对同一有序输入集合和全部输出，原样续出唯一 NFT 并付款给持有人。普通转让不能进入此路径。换根、名字、轮次、出点、受益人及复制锁按所涉层分别测。当前同锁假 NFT 仍能通过局部 Script。
4. claim-proof compare 成功只表示对照完成。claim-proof verify 当前返回 native_verifier_unavailable 和退出码 3。缺能力、输入无效和验证通过必须分开。无数据的大小、出证耗时、峰值内存和节点政策保留未知。

**BASE 留档。** [离线求值](../reference/check_base_air.py) 使用 Plonky3 0.5.3 的[统一 AIR](../reference/base-air/src/sha.rs)。八笔共 508,048 字节。移除原 508,336 列独立解析行，固定布局解析直接读取 SHA 输入列。8,192 行，每行 7,664 个主列与 151 个预处理列。新增 424 个主列分别保存 256 位暂停的 SHA 状态、32 字节前驱 txid 和 136 字节竞价字段。双哈希终值传给下一笔的前驱字段，两个竞价槽及 Lease 继承同一组适用字段。根、交割 txid 和状态摘要直接约束到 191 字节声明。

SETTLE 第 131,381 字节起（从零计）的 15,232 字节 TxOut 占 238 个数据块。每块夹在相邻两行交易压缩之间，逐字节约束前 11 和后 53 字节，另有一行填充。两路交错交换压缩状态。固定预处理从编入程序的归档读取 Path 与 Free/竞价的公共代码段，限定此版脚本，不能由见证指定。仍须在证明验证器中绑定该预处理及 AIR 身份。

原九项结构反例、改前像沿用旧 txid、改输出重算 txid 仍用旧状态摘要均被拒。保持 SHA 见证而替换 NFT 持有人字节同时违反字节分解和竞价字段约束。本机 release 正例含局部检查 0.999 秒，全套 13.56 秒，峰值 RSS 28,475,392 字节。仅为流式调试求值，未出证。零 BID 历史独立于竞价测试。后续固定前驱 STEP 见下文双证明复验，仍缺完整脚本和资金来源验证。目标是 BASE 认证交割，STEP 仅接上个认证终点和本次授权交易，原生 CLAIM 在域名 NFT 输入终验一次，解锁所选匹配分润并原样续出 NFT。保持 191 字节声明，不逐步重带前缀树。

```sh
# projects/namespace, macOS
RUSTUP_TOOLCHAIN=1.95 CARGO_TARGET_DIR=/tmp/namespace-v11-air-build python3 reference/check_base_air.py
gzip -dc reference/fixtures/claim-v11/base.hex.gz | xxd -r -p | /usr/bin/time -l /tmp/namespace-v11-air-build/release/namespace-v11-base-air
```

## Namespace 应用入口（#378）

[namespace_app.execute](../reference/namespace_app.py) 是本地业务入口。应用传入动作、已解析的父交易及业务材料。CLI 用 `python reference/offline_registration.py app --help` 查看动作，读取交易十六进制文件或标准输入并调用同一函数。4thGraph 提供锁识别、状态断言、Script 和 WASM 构造。Namespace 选择相容合约、准备证据、费用及交易模板。调用方钱包负责签署和广播。应用不能传入验证器、根策略或证明路线。`claim-proof` 仅用于开发对照。

| 应用动作 | Namespace 使用的现有能力 | 离线交付边界 |
| --- | --- | --- |
| root、prefix、lookup、expand、open | v9 [Path](../reference/offline_path_cli.py) 与拍卖 WASM | root 返回 history。将该字段按原始十六进制行保存给 --history。money 是公共控制，money. 是终止名。从最深控制点返回逐笔计划，使用合成赞助。OPEN 返回报价表和绝对高度门槛。 |
| resolve | [Zone 开启验证](../resolver/fourthgraph/namespace/bsv_direct_lookup.py) | 给定终止 Lease 历史和 --opening JSON 的 record、offline_guard，验证顶点 A 记录。Overlay 提供材料，不判定权属。本入口不联网。 |
| bid、settle | v9 prepare_bid、prepare_settle | 输入当前竞价对与资金交易，BID 另需参与表。返回未签交易、合约解锁材料、费用及资金签名摘要。时间资格未知。Path 历史读端尚不支持插入 BID 后的回放。 |
| query、import-beef、list、buyout、cancel | v7 [挂牌构造器](../reference/offline_sale_cli.py) | 一口价挂牌。用父交易文件或 --outpoint 与标准输入的 BEEF 核对卖家授权，导入返回两笔材料。收录、完整祖先与当前可花费性未验。 |
| transfer、renew、zone | v8 [持有人构造器](../reference/namespace_project/direct_fixed_lease.py) | 返回模板、签署摘要及费用。zone 更新承诺根，解析收费另计。 |
| shares、claim | v11 锁与 [require_native](../reference/claim_abi.py) | 只扫描指定 --source 中匹配 money. 的输出。对显式选取的两份与一份 Lease，缺认可验证器时退出 3，无交易。 |

各版本是独立夹具，不能串成一个已部署合约。absent_in_history 仅表示提供的历史未找到，history_unverified 表示有材料但链状态未验，preview 表示可离线检查的模板，unavailable 表示缺少能力或证据。所有结果均为 chain_verified=false、currentness=unknown。只有可信链视图才能报告已确认当前状态。[回归](../reference/check_namespace_app.py) 分别在同一 OPEN 上准备 BID 与 SETTLE，并在交割分支验证 Zone。

### 同一部署的连续离线路径

运行 `python reference/offline_registration.py app --v11 root`，或调用 `namespace_app.execute("root", v11=True)`。每次都把 --v11 放在动作前。将返回的 history 字段按原始十六进制行保存，后续用 `--history FILE` 传入。仅用成功预览返回的 history 更新文件。后端重建根，与存档交割身份核对，逐笔验证前驱和合约见证。下一步直接使用历史推导的竞价对和参与表，不由调用方另选根、门槛或验证器。

[CLI 连续回归](../reference/check_namespace_v11.py) 扩展 money，money. 以 6,400 sat 开拍，加价到 6,800，交割消费最新两个出点。查询得到赢家、Zone 和 52,500 块额度。zone 准备花该 Lease 的未签模板，不推进历史。moneygod. 以该锁规定的 6,400 sat 开拍，从保留的 money 控制槽 2 扩展。子名 OPEN 在槽 7 产生一份 100 sat 分润。CLAIM 缺第二份分润和原生验证器，不从其他历史补入注资。

沿用存档 isolated-two-share-v11 根。原 Path 已固定中间控制层的通用 Free 哈希，应用仅开放 money.、moneygod. 两个具名终止点。绝对夹具门槛分别保持 114、130，不推断相对截止或确认。资金为合成材料。含 BID 的历史独立于零 BID 证明向量。不支持的市场和 BEEF 动作返回 unavailable（3），损坏历史或错误根失败（2）。不带 --v11 时仍保留旧独立示例。

## CLI、证据与链上时序

`offline_registration.py` 提供 path-init、path-expand、path-query、path-open、挂牌与成交、transfer、inspect-lease 和 claim 等隔离入口。不同版本支持的动作不同。[复跑命令](../docs/offline-registration.md) 标明各入口边界。读名只需锁本身。BEEF 可携带交易与已有证据，无证明的传输包只提供交易字节。收录验证仍要独立选择同链区块头和交易树形状。确认收录、从根到指定出点的合法来源、当前可花费性和期限分别核对。缺少任何必要证据时返回未知，不得将旧收据或 Overlay 答复当作证明。

最后有效报价于 H 确认，H+1 至 H+3 不可交割，H+4 起可交割。此后仍可加价。有效 BID 若先确认，消费旧状态并从新 H 重算。SETTLE 若先确认，竞价结束。以选定链上同一出点的确认消费为准，节点先看到哪笔不决定顺序。

定向回归计划（待认证高度）。逐块拒绝 H+1、H+2、H+3 的 SETTLE，接受 H+4 的合格交割。分别令新 BID 在 H+3、H+4、H+5 先确认，检查旧交割失效且新交割分别最早 H+7、H+8、H+9。反向令 SETTLE 于 H+4 或更晚先确认，检查旧槽 BID 无法再消费。交换到达顺序复测。缺少可信 H 时返回时序不可验证。

赢家新一期从 SETTLE 确认高度 S 起算，到期高度 S+52,500，宽限 4,320 块。首报可预付应付占用费并承诺一期，后续 BID 与交割不重复收。改 Zone、使用或领取分润均不重置。到期不自动回收。宽限结束后 OPEN 与原持有人的合法 RENEW 争用同一 Lease，OPEN 确认前仍可续。自愿转让是否叠加有效剩余期未定。验收须另测推迟交割、宽限边界与两种确认顺序，现有夹具未认证 S。子域的授权受父域有效期和委派约束。

**`.yes` 是 Namespace 的原生顶级域。** MOSAIC 通过内建 Namespace 解析器查询 `orion.yes` 等名称，不向公网 DNS 根查询。**YES.name — Your Entry Service for Namespace names.** YES.name 是面向传统客户端规划的可选兼容入口；本源码预览不交付或启用该入口。

## 读取与连接

| 边界 | 接收方的核验责任 |
| --- | --- |
| Namespace 解析器与 Overlay | 服务方传递交易历史、入块和覆盖证据、委派及 Zone 证明。读取方独立选择根、规则、链和目标，核对来源、当前未消费的 Lease、父域授权、代际与有效期，并按承诺根核验请求的名称和类型。 |
| 本地视图 | 应用证明字节与区块头等独立链数据分开计量。另开进程读取同一快照不会增加独立数据源。视图变化后重新核验。覆盖不全时结果未知，只有有效的不存在证明才能确认记录不存在。 |
| MOSAIC 宿主 | 显式选用的 Hosted 构建可核验本地选定的 A 记录并保留证据摘要。答复不提供端口、传输方式或对端密钥。该构建未核验实时新鲜度，也未接入默认 Launcher。 |
| 连接 | 计划中的下一步需要独立获准的对端与传输绑定。MCHP 必须认证该对端，MCAP 必须允许在同一 Edge 上执行请求的操作。无授权时止于已核验地址。公共 DNS 桥接属于可选的外部服务。 |

缺少证明、代际不符或授权过期时，解析器不返回可用地址。即使地址已核验，对端身份仍未认证。

### CLAIM 公开输入 ABI 与后端判定（#486）

在 v10 夹具环境运行 `python reference/check_claim_abi.py`。[实测向量](../reference/fixtures/claim-abi.json) 分开固定原 v10 历史和重建的 v11 历史。回放 JSON 的二进制投影固定为 191 字节。下标从零开始。

| 偏移 | 内容 |
| --- | --- |
| 0 | ASCII YNSLIN01 |
| 8 | 获准根出点，32 字节线序 txid 加 u32LE 索引 |
| 44 | 32 字节部署域 |
| 76 | 06 加 ASCII money. |
| 83 | 32 字节发行轮次 |
| 115 | CLAIM 实际输入 0 出点，同上编码 |
| 151 | 完整序列化 Lease TxOut 的 SHA256 |
| 183、187 | 首期和当前区块额度，各 u32LE |

大标量域候选按顺序分为六个 31 字节及一个 5 字节小端无符号整数，逐段约束位宽，不取模。只覆盖本例名称。历史声明不含证明和当前签名。动作 09 另从同一认证前像强制检查输入顺序、完整输出、持有人授权和原样后继。互换分润顺序只改变输入承诺，少付会改变输出承诺。

[接口](../reference/claim_abi.py) 按关系标签、CODESEPARATOR 后 Lease scriptCode 与完整分润锁各自的 SHA256 查部署批准表，分别固定验证器指令字节及密钥文件的 SHA256。两项目前均空，两个版本均拒绝接入。加入真实验证器会改变代码和后续出点，需重新发行并重建向量。部署根需独立锚定，不能让调用人选择，也不能在决定根 txid 的代码中硬编码该 txid。

两版 14 笔原始前驱分别为 1,294,827 和 1,296,402 字节，不含领取、赞助父交易、外部策略或证明封装。v11 领取 95,113 字节，其中解锁脚本为 15,525 + 32,071 + 32,071 字节。直接附一次全部前驱合计 1,391,515 字节，尚未计入验证器和封装变化。更大的解锁脚本还会要求后续领取更换固定 fd 长度解析。

| 现有材料 | 缺口 |
| --- | --- |
| YNSDIR08 读取上限 100 MiB | 首次交割封存，无具名转让授权和唯一后继延续。读取上限无法推算证明大小。 |
| [Goldilocks](../../goldilocks-stark-verifier/docs/spec.en.md) 证明 71,984 字节，示例锁 137,670 字节 | 固定 15 次加法。[转让门控](../docs/stark-transfer.md) 从合成 Lease 开始，授权另验，缺根路径及历史约束。 |
| [BabyBear](../../plonky3-stark-verifier/versions/v0.2.0/measurements.json) 证明 71,504 字节 | 固定斐波那契关系。单段 transcript 无法覆盖全部状态转移、承诺打开与最终验证。 |
| [奖励基准](../docs/stark-rewards.md) 收据 209,774–223,386 字节，Groth16 裸证明 192 字节 | 奖励算术缺交易解析、字符槽、授权签名和唯一 Lease 输出。 |
| [Groth16 Script 链接器](../../../docs/groth16-script-link.md) | 可在编译时固定组件。仍缺本关系电路、密钥、受约束的公开输入适配和动作 09 强制消费验真结果。 |

以上数字来自不同关系，完整证明大小未知。

#### 第一条缺失约束的预算

在 ABI 夹具环境运行 `python reference/check_claim_hash_budget.py`。[SHA 源码](../../../apps/charter/projects/groth16/circuits/sha256_bytes.circom) 依赖的 mimo_relation.circom 在本工作树缺失，[父交易检查点](../../../apps/charter/projects/charter/circuits/parent_checkpoint_relation.circom) 按每项 10 字节定位输出。首先须把规范根交易双哈希和索引零绑定到 ABI [8,44)，解析第一次 EXPAND 对该出点的消费，约束字符边及唯一指定后继，再对 EXPAND 双哈希供下一步引用。宿主测试只核对哈希链接。两笔共需 34 + 99 次 SHA 压缩，估算约 3,673,520 个源码级乘积。14 笔 txid 在 v10 和 v11 分别约 559,577,152 和 560,267,552 个，v11 状态另需 6,601,880 个。

假设 Unsigned 每位一个布尔乘积，化简前每次压缩计 27,112 个乘积。未计线性行、交易解析、字符分支、ForkID 重建或验签，未实测编译后 R1CS。先恢复经审查的依赖并实测首条边，再考虑扩展。完整关系还须约束 secp256k1 持有人授权和唯一后继序列化，现有 Forth 内核不能直接提供 Circom 约束。即使已有兼容第一阶段参数，新的 Groth16 R1CS 仍需电路专用第二阶段和新验证密钥。本次未执行 setup。

#### 从 SETTLE 递归延续（#487 与 #488）

运行 `python reference/check_claim_continuation.py`，可加 `--receipt PATH/confirmation.receipt` 对照原 proved1 收据。[归档摘录](../reference/fixtures/claim-v8-edges.json.gz) 含 #487 交割 journal、#488 预期 journal 以及 81d0efed 所固定 history.json 的原始签名交易与四份 100 字节声明。224,394 字节收据从偏移 222857 起包含 #487 的完整 journal。本检查比对归档字节，未重新调用 SDK 验证收据。两份 journal 只有 [8,40) 的 guest image 不同，不能替换。ab 的 [244,276) 线序 txid 加零索引等于 UPDATE 输入 0。之后 TRANSFER、RENEW 逐笔相连，宿主复验每个持有人输入 Script。额度依次为 20、20、20、30。历史证明只到交割。

新发行图须由递归 STARK 验证指定 guest 的前置证明和获准根，才能接受交割声明。V8 根、域、标签哈希、轮次、交割 txid、锁哈希、期限分别从偏移 136、72、436、276、244、516、504 开始，不能直接作为 v11 具名基底。旧 100 字节声明使用双 SHA256，需从原始输出重新计算单 SHA256。191 字节声明保留 [0,115) 和 [183,187)，授权转让后只替换 36 字节出点、32 字节状态哈希及 4 字节当前额度。强制原持有人授权、唯一后继、52,500 到 105,000，以及 CLAIM 输入 0 与不变输出 0。当前未花费和过期另验。宿主以 v10 存档验证条件延续，v11 批量夹具也接入同一检查。两者均没有新基底证明。递归 STARK 为主线，BLS12-381 可选外壳，#492 BN254 仅作历史接口参考。

#### v11 证明输入归档

在夹具环境运行 `python reference/claim_v11_fixture.py`，默认仅读档复验，不签名。仅需从公开合成夹具重新生成时加 `--export 新目录`。[清单](../reference/fixtures/claim-v11/manifest.json) 固定交易次序、配置哈希、两个排除的历史 image 及解压后文件的 SHA256。每个 gzip 文件每行一笔完整小写十六进制交易，以 LF 结束。`claim_v11_fixture.read(ARCHIVE)` 返回交易分组与两份 191 字节声明。

* BASE 仅使用 base 第 1–8 笔，从根到 money. 交割。settle.bin 为预期输出。当前没有获准的 v11 guest 或 BASE 收据。
* 延续步骤使用最后一笔 BASE 和 transfer 第 1 笔，包含持有人原始授权。endpoint.bin 标识 CLAIM 实际消费的 Lease，JSON 便于核读。
* child 第 1–5 笔保留 moneygod. 支线，另存 deposit 与 claim。仅第一份分润来自 OPEN。funding 依次对应 base 第 2–8 笔、child 第 1–5 笔、转让和领取。根、赞助和注资的种子输入为合成边界，不具备链上前史。归档不证明当前可用、未过期或已收录。

#### 单层递归候选（隔离 rc2）

[离线复跑入口](../reference/recursion-rc2/README.md) 固定 Plonky3-recursion 3a69ba61 和 p3 0.9.0-rc.2。它从同一 v11 材料重新出两份内层证明。外层电路中两个 FRI 验证器分别绑定编译的 AIR 和预处理承诺，逐字节断言 BASE 的 SETTLE 检查点等于 TRANSFER 前驱，仅将最终 191 字节作为外层声明。替换中间交易 ID 被电路拒绝，替换最终出点被可信外层验证器拒绝。

该候选已生成一份 1,154,161 字节的透明外层证明。它验证固定八笔发行历史与一次授权转让的组合。验证关系由本地固定模板和编译代码重建。仍依赖已认可的合成历史和 Q=G，未覆盖通用持有人、任意层数的 STEP、实时可花费性或原生 CLAIM。下文保留 0.5.3 的独立基准。

[原生 CLAIM 诊断](../reference/recursion-rc2/README.md#native-claim-boundary) 在 Chain-gang 的独立 Script 上下文中解析真实外层文件，逐字节绑定签名前像中的 NFT 出点和交割后不变的 Lease，并检查七表查表终值的两个坐标和。相反方向修改两个终值仍能通过求和。固定版本从可信验证器取得域分隔参数和预处理承诺。原生 Poseidon2 回放至 zeta，与存档挑战比对可发现上述抵消修改，但改动开口仍可能通过。尚缺 AIR、查表和商多项式恒等式及 PCS/FRI 开口验证，故候选入口始终拒绝。原有 v11 交易不包含此片段。

#### 固定归档 BASE 与 TRANSFER 双证明复验

八笔 money. 发行历史从合成根经五次扩展、OPEN 到 SETTLE，无中间 BID。Archived 以验证方编译的原始归档补齐所有自由字节，包含解锁脚本和收款输出。SHA、解析、两条拍卖输入及唯一交割输出仍在 AIR 内约束。该证明依赖事先认可的特定历史，不能验证陌生脚本的执行、资金来源或确认高度。

BASE 公开 191 字节 settle.bin。STEP 依次公开 endpoint.bin 和同一 settle.bin，各 191 字节。后者仍固定为合成公钥 Q=G 对应的前驱。421 列预处理中的两个新增选择器在第 242 和 728 行分别将交易输入 0 和 ForkID 前像的 36 字节出点绑定到该前驱的 [115,151) 字节。当前宿主分别验两份证明。下一个递归验证器须在内部验两份对应的 FRI、AIR 和预处理承诺，逐字节约束公共检查点相等，只公开最终 191 字节。离线缓存没有适配此配置的 Plonky3 递归验证器。原生 CLAIM 仍不可用。

在 projects/namespace 运行。复验已有文件时跳过 generate。新生成须指定未占用路径。

```sh
export V11_STEP_PROOF="$PWD/reference/base-air/target/v11-linked.bin"
pair_test() {
  RUSTUP_TOOLCHAIN=1.95 CARGO_TARGET_DIR=/tmp/namespace-v11-air-build cargo test --offline --locked --release --manifest-path reference/base-air/Cargo.toml --bin namespace-v11-base-air "transfer_binding::gold::step::proof::$1" -- --ignored --test-threads=1 --nocapture
}
pair_test generate
pair_test verify_pair
```

```text
host-fri-pair-v2   SHA256
profile             af82a14cf1350eb84dffe5abedad2e7a72e5988921556a68a4d3fa0bc0a163ff
settle.bin          b84d1f39d13fafaaf4fe9557f79b12d9b303fa8ad9ba93aade0bcb27035b4f81
v11-linked.base.bin be129b2f42af1b0a3affa58320c700936dfc4560bbeb94d64b2aa7b0170f4bdb
v11-linked.bin      2d84f154278861506fff2197ed42298b538cfa3f0e8825b4c74f27abdaf320c1
```

#### bcfbee3a · v11 TRANSFER 授权见证

[owner_step](../reference/claim_step.py) 接受受信根、已认证的 SETTLE 声明、实际父交易、已签 TRANSFER、资金父交易和固定策略。返回前后 191 字节声明、输入序号及出点、原始 ForkID 前像、公钥和 DER 签名。夹具仅固定前序声明，尚无 BASE 证明。步骤无需前缀树或未来 CLAIM。测试另核 CLAIM 输入与原样续出。

归档输入 0 使用 22,000 sat 的旧 Lease、分隔符后的 scriptCode、0x41 和 70 字节 DER 签名。复用 prepare_lease 复算持有人 HASH160、同名后继、付款和 52,500 → 105,000 额度。Script 本地求值器执行旧锁。[Rust 测试](../resolver/src/owner_step.rs) 用 Reader 和 k256 独立核对 15,248 字节前像和低 S 签名。替换买家并同步更新意图、前像及 txid 仍验签失败。换公钥和改前驱槽分别违反持有人和输入绑定。

这些是宿主检查。STEP 仍需在证明内认证上个端点，约束相同交易字节的解析、HASH160、ForkID 双 SHA-256、所有付款与唯一后继。对于 secp256k1，要规范解析压缩点 Q（曲线、奇偶、非无穷）、DER 及 r,s 范围，按配置约束低 S。以摘要大端整数 z 和群阶 n 约束非原生模运算及进位，验证 s·w ≡ 1、u ≡ z·w、v ≡ r·w (mod n)，R = uG + vQ 非无穷且 x(R) mod n = r。宿主成功标志不能作为证明输入。

```sh
export GOPROXY=off GOTOOLCHAIN=local CARGO_NET_OFFLINE=true RUSTUP_TOOLCHAIN=1.95 PYTHONPATH=reference:../../src:resolver/python:resolver/fourthgraph/namespace; uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/check_claim_step.py
RUSTUP_TOOLCHAIN=1.95 CARGO_TARGET_DIR=/tmp/namespace-v11-owner-step cargo test --manifest-path resolver/Cargo.toml --offline --locked --lib owner_step -- --nocapture
```

#### 归档签名的独立曲线约束

[enforce](../reference/base-air/src/owner_curve.rs) 复用本机 ark-secp256k1 0.5 的 R1CS 曲线组件。输入为调用方的 33 字节压缩公钥、70 字节 DER 加 0x41 和 32 字节摘要变量。仅支持归档中 r、s 各为 32 字节无前导零的正整数形状，并约束低 S。检查有限曲线点 Q 与 R、公钥横坐标及奇偶。因群阶 n 为素数且 s 非零，直接约束 sR = zG + rQ 等价于逆元形式。摘要全部 256 位参与标量乘。两个 128 位整数等式用布尔进位约束 x(R) = r + b·n，b 为一位，最高位不允许溢出。

[定向回归](../reference/base-air/tests/owner_curve.rs) 读取已签 TRANSFER，核对前驱、端点与 15,248 字节前像的摘要。原签名满足 8,411 条约束（6,958 个见证变量）。换接收者并重算意图、付款承诺、前像及 txid 后，无论重算 R 还是沿用旧 R 均不满足。另测编码、标量、签名者、见证点和摘要，共 13 个反例。

此处 SHA 与交易提取仍在宿主。后续 STEP 必须从同一已认证交易约束派生摘要、签名、公钥和持有人 HASH160，再关联 191 字节端点。secp256k1 基域上的 R1CS 与 Goldilocks AIR 不能直接拼接，也不能直接使用 BLS12-381 标量域电路。尚未实现跨域证明组合或递归验证，未出证。

```sh
RUSTUP_TOOLCHAIN=1.95 CARGO_TARGET_DIR=/tmp/namespace-v11-air-build cargo test --offline --locked --release --manifest-path reference/base-air/Cargo.toml --test owner_curve -- --nocapture
```

#### v11 TRANSFER 字节绑定及验收

[绑定回归](../reference/base-air/src/transfer_binding/mod.rs) 在固定 SETTLE 与资金父交易的配置下共享 252 个组件字节（买方 20、hashOutputs 32、压缩公钥 33、x² 32、签名含类型 71、交易 ID 32、签名摘要 32）。这些内部输入不替换 191 字节声明。Goldilocks 逐字节约束付款输出、完整交易和 15,248 字节前像的双 SHA-256，固定其余交易模板。公钥横坐标平方使用十六个 16 位 limb、22 位有偏进位和规范范围检查，约束 x² = qp + r，最高进位为零。R1CS 使用同一公钥变量计算 SHA-256 和单块 RIPEMD-160，匹配旧 Lease 持有人，约束前像双哈希并把结果直接传给曲线关系。完整绑定例有 187,895 条 R1CS 约束，包含原曲线检查。交易 ID 由 Goldilocks 侧绑定。

刷新买方及全部哈希后 Goldilocks 满足，原签名失败。换成相反奇偶的有效公钥，持有人检查失败。高位截断、错误进位、x=p+1 与替换前驱也被拒。当前仅在同一输入上分别求值。仍需由验证器绑定两套约束、配置和相同公开字节，并验证从 BASE 到 STEP 的真实递归证明。禁止以宿主布尔值放行。

[同部署矩阵](../reference/check_v11_matrix.py) 使用 4thGraph 的 Chain-gang 适配器及 tools/requirements-chronicle.txt 指定版本。测试高度只选执行规则。根和资金父交易为受控夹具。所有行的真实节点、矿工策略、确认高度及当前可花费性均未测试。

| 动作 | Chain-gang 完整输入 | 离线视图或应用 |
|---|---|---|
| Path → OPEN → BID → SETTLE | 6,400 → 6,800 通过，6,799、错付款和旧赢家被拒 | 同一 OPEN 上新 BID 或旧交割先消费，另一笔随后均被拒。加价分支向新赢家交割 |
| 无加价 SETTLE → TRANSFER | 原签名通过 | 该分支承接归档的 191 字节端点，不能拼接到加价赢家 |
| RENEW、Zone | 无同图已签样本 | 只准备未签模板，分别延长一期和保留期限 |
| LIST、BUYOUT、CANCEL | 未接入 v11 | 返回 unsupported_v11_market_path |
| 一个 NFT 领取两份分润 | 现有局部锁通过，未含来源证明 | 一份来自 moneygod.，另一份为合成存款。真实与复制锁都返回 native_verifier_unavailable，不生成正式模板。仍缺原生拒绝同锁假 NFT |

```sh
RUSTUP_TOOLCHAIN=1.95 CARGO_TARGET_DIR=/tmp/namespace-v11-air-build cargo test --manifest-path reference/base-air/Cargo.toml --release --offline --locked --bin namespace-v11-base-air transfer_binding -- --nocapture
# In the offline fixture environment with the pinned tx-engine
PYTHONPATH=reference:../../src:resolver/python:resolver/fourthgraph/namespace python reference/check_v11_matrix.py
```

#### 固定前驱的单一 Goldilocks STEP

[STEP](../reference/base-air/src/transfer_binding/step.rs) 把已签 v11 TRANSFER 的哈希与曲线关系放在一个 Plonky3 AIR。公开输入仅为 191 字节 YNSLIN01 后继声明。252 个组件字节成为逐行保持一致的内部列。输出表、完整交易及 ForkID 前像各自双 SHA-256，唯一 Lease 的序列化 TxOut 单 SHA-256。接收者字节在意图、付款表、交易和 Lease 状态中相同。声明承接根、money.、轮次、初始额度，并绑定新 txid、槽 0、状态摘要和 105,000 块累计额度。

验证配置固定 settle.bin、同一父交易、资金输入、脚本及费用布局。配置生成时核对父交易哈希、状态、原持有人 HASH160 和固定前像部分。这份夹具的压缩公钥 Q 恰为生成元 G。AIR 逐字节约束签名者为该固定密钥，未实现任意公钥的动态 HASH160 或前序证明认证。验证端必须独立固定这一 AIR 和预处理，不能接收见证方指定的配置。

固定 70 字节 DER 形状下，r 和 s 为无前导零的正 32 字节整数，s 另限低半阶。r 大于 p−n，故只可能有 x(R)=r。约束 −R 在曲线上，用 16 位 limb、有限范围的商及有偏进位验证仿射加倍和加法。自 17G 起，对 z、r、s 的 256 位依次加倍并按位加入 G、Q、−R，终点须为 2^256·17G，即 zG+rQ−sR 为无穷远点。拒绝零分母，特殊中间点未作通用支持。宿主只生成见证，不提供验签结论。

实测 2,048 行，15,489 主列，419 预处理列，符号最高次数 5。原件满足，16 个反例均拒绝。买方、同锁替换父交易、签名者、签名和付款五笔反例与 4thGraph Chain-gang 的 txid 逐一核对。复制父交易后原签名不匹配，不能据此推断 CLAIM 能原生验证溯源。仍缺递归 BASE 认证、生产验证器及原生 CLAIM。市场与节点状态沿用上表。

```sh
RUSTUP_TOOLCHAIN=1.95 CARGO_TARGET_DIR=/tmp/namespace-v11-air-build cargo test --manifest-path reference/base-air/Cargo.toml --release --offline --locked --bin namespace-v11-base-air transfer_binding::gold::step -- --nocapture
# In the offline fixture environment with the pinned tx-engine
PYTHONPATH=reference:../../src:resolver/python:resolver/fourthgraph/namespace python reference/check_v11_matrix.py --step-only
```

#### v11 TRANSFER 单步宿主证明

Plonky3 0.5.3 使用上述同一 AIR 和固定 SETTLE 前驱、公钥 Q=G。验证方重建预处理表承诺，按规范顺序将 endpoint.bin 的 191 个字节逐个映射为公开域元素。host-fri-v1 将源码、锁定依赖及夹具的配置摘要绑定进挑战记录。透明 FRI 不隐藏见证。尚未递归证明前驱来源，不能用于任意持有人或原生 CLAIM。

生成至序列化耗时 33.87 秒，证明 8,926,893 字节。独立进程从磁盘复验通过，连同五个拒绝用例共 1.38 秒。分别更换交易 ID、输出序号、状态摘要、配置身份或预处理承诺均失败。下表 preprocessing 为承诺的 bincode 编码摘要。从 projects/namespace 执行，已有 reference/base-air/target/v11-step.bin 时只运行 verify_saved。生成拒绝覆盖，可用 V11_STEP_PROOF 指定新路径。

```sh
step_test() {
  RUSTUP_TOOLCHAIN=1.95 CARGO_TARGET_DIR=/tmp/namespace-v11-air-build cargo test --offline --locked --release --manifest-path reference/base-air/Cargo.toml --bin namespace-v11-base-air "transfer_binding::gold::step::proof::$1" -- --ignored --nocapture
}
step_test generate
step_test verify_saved
```

```text
SHA256
profile       11835fd471562340d8f636f40dbe520ad3d9a3a359b3cf8c8e8e196059409340
preprocessing e62b9eb42d2a6bef49caa9babd28a0122f06b848cacc8641bf4165520e39eff5
endpoint.bin  6df595425212cbcb1e0f7986d7935c37bc445067d46f89e0a64603fdf6d148d1
v11-step.bin  3955627c39759084a7b425c0609feec007632d97089a5f9fd9c3742a6283816c
```

#### 三条候选路线共用的 project-contract 接口

离线构建环境运行 `python reference/offline_registration.py claim-proof compare --wasm`。用 `claim-proof verify --route stark`、`groth16` 或 `plonk` 请求原生验证，当前均返回退出码 3。`python reference/check_claim_profiles.py` 覆盖这些调用。固定的 4thGraph 构造器重建三个 Lease 锁。CLI 固定候选描述并逐字节检查编码。验证器哈希留空。反例 ID 沿用原见证，仅用于对照，未对变更交易重新签名。

三条线使用相同的 191 字节、同笔 CLAIM 和相同资金。输入 22,000 + 100 + 100 + 5,000 sat，输出 22,000 + 200 sat。输入锁合计 16,920 字节，解锁合计 79,667 字节，整笔 95,113 字节，包含原样续出的 Lease。加入验证器会改变发行图和出点，链接前比较同一归档，链接后另列新图。

| 独立适配器 | 接入条件 |
| --- | --- |
| claim_stark.py | 约束 191 个字节，独立固定 AIR 语义、预处理承诺、轨迹域、域扩张、挑战器和 MMCS。可信配置固定吹胀率、最终多项式长度、折叠元数、查询数及两项 PoW。只核对形状无法认证关系。动作 09 必须强制全部递归、打开和 FRI 检查。 |
| claim_groth16.py | 六个 248 位和一个 40 位整数，严格检查位宽。完整直接关系需要电路专用第二阶段、VK 和强制执行的七输入链接。[#454 四输入包](../../groth16-bls12-381/docs/four-input-package.md) 不能替代。 |
| claim_plonk.py | 仅复用标量编码。先约束完整 STARK 验证器，再量填充及盲化行数、商多项式拆分和最高承诺次数。独立实现 PLONK 恒等式、挑战及 KZG 配对。检查参数来源、子群、点编码、基底、G1 幂、G2 与 tau-G2。 |

仅核查本地 p3-fri 0.5.3 参数定义，未在线核验 Plonky3-recursion 或 Midnight SRS。若有 2^25 个可用幂，保守筛查行数上限为 33,554,432，次数上限为 33,554,431。无实际外壳可测。三线完整证明、链接锁、见证、整笔大小、出证时间及内存和节点政策均未知。后续统一节点版本、激活时代、政策和费用对比，记录超时。#454 中性例锁、见证、交易分别为 282,273、1,316、1,379 字节，标准预算超时。无关加法例分别为 137,670、73,013、73,078 字节。不得据此推算本关系成本。BN254 和迁移提案均不进入运行时选项。
