# Coloroot 验收计划

议题 #247 跟踪 Coloroot 从 Forth 构造到独立钱包收款的整体验收。编译和链接产物复用 #205，独立花费回放复用 #206，共用宿主接口接入 Token Foundry #283。Coloroot 定义自己的发行、代币识别与守恒规则。[#247](https://github.com/linzhm/4thGraph/issues/247) · [#205](https://github.com/linzhm/4thGraph/issues/205) · [#206](https://github.com/linzhm/4thGraph/issues/206) · [#283](https://github.com/linzhm/4thGraph/issues/283) · [协议](spec.zh-CN.md) · [SDK 需求](sdk.zh-CN.md)

## 验收关口

| 关口 | 执行和通过条件 | 留存证据 |
| --- | --- | --- |
| A · 冻结 CR02／CR03 基线 | 用真实归档交易的参数运行 Forth 构造器。代币锁、完整序列化 TxOut 和各实际持有人 `vin` 的解锁字节与归档逐字节相等。包括同一拆分的两个输出和异父合并的两个持有人输入 | 版本、原始交易、精确出点和逐字节比较结果。历史字节、证明镜像批准与回执原样保存 |
| B · 编译器中性夹具 | 先用无 Coloroot 规则的夹具验收 #205 的构建和链接，以及 #206 对编译制品的独立 Script 回放。汇编重组得到同一 Script。WASM 通过实际 ABI 运行，独立回放使用实际父交易和编译所得 Script | 固定源码、工具版本、构建命令、产物摘要、调用和独立引擎回执。中性路径可复用于其他项目 |
| C · Coloroot 首个 WASM 关口 | 使用 CR03 v0.1.4 的获准配置构建真实模块。执行 `build_lock` 和 `recognize`，宿主独立按清单重建完整锁，并对照归档 `TxOut`。错代码、错模板、错制品在各自边界拒绝。CR02 保留关口 A 的原生字节验收 | Forth 源、完整 Script／ASM／WASM、固定 manifest、批准值、实际 ABI 请求和返回、正反用例结果 |
| D · 多输入花费夹具 | 先用中性夹具确认候选交易和多个输入的准备、独立授权与原子组装语义，再接入 Coloroot。完整覆盖 `1→1`、`1→2`、`2→1` 的真实前序、精确 `vin`、有序输出及分离的签名／证明。签后交易逐输入交给固定版独立引擎 | 候选、各输入请求和见证、完整签后交易及父交易、签名覆盖、Script 回放和反例拒绝阶段 |
| E · 新发行和新交易 | 使用获准的新 profile 和新测试出点签发 10,000 染色聪，生成新发行收据。实际转账得到新 `txid`，持有人从本轮收到的出点再花。分别记录 Script 复验和 BSV Node regtest 入块 | 实际锚、资金和验证器出点、签后原文、完整输入回执、区块证据、基础与续证镜像批准 |
| F · 独立冷钱包递归验收 | 无历史缓存的独立接收端验证本笔定稿原文、包含证据和目标 `vout` 的 zk 收据。拆分的两个 `vout` 各自验真，分别转手后合并。续证者使用上一收款方交付的实际前序收据。合并必须认证两路不同父交易的实际代币出点 | 每个目标出点的交付包、收款回执、出证与验真版本及耗时、收据大小、祖先读取数、包含和当前花费状态 |

## 首个 Coloroot WASM 夹具

1. 取 [CR03 v0.1.4](../versions/v0.1.4/manifest.json) 的真实发行输出。固定网络、发行锚出点、规则摘要、版本、编译产物和本地批准的包摘要。重算父交易 `txid`，从指定 `vout` 取实际金额和完整锁。出点、金额和锁按 ABI 提供给识别入口。
2. `build_lock` 使用获准的 `profile@template_version` 和定宽持有人公钥。`recognize` 返回匹配的公钥参数。版本、发行锚、规则摘要和批次资金交易 ID 由获准模板固定。金额由宿主从真实 `TxOut.value` 提取并按协议校验。发行溯源在关口 F 验收。
3. 比较完整锁和序列化 `TxOut`。状态是 103 字节身份加 33 字节公钥，经 `PUSHDATA1` 推入，随后是 `OP_CODESEPARATOR` 和精确版本的代码。`TxOut` 包含 8 字节金额、CompactSize 脚本长度和完整锁。把已识别的持有人参数送回 `build_lock`，输出应逐字节一致。[Forth 构造器](../forth/token-constructor.fth)
4. 分别记录改动代码、身份字段、模板版本、参数长度、清单批准摘要和模块字节后的拒绝位置。模板套件的见证构造调用返回 `UnsupportedPath`，多输入装配在关口 D 验收。[项目包与 WASM ABI](../../../docs/project-contracts.zh-CN.md)

现有本地基线可从仓库根目录运行。后一个命令使用支持 WASI reactor 的 Go、Node.js 和固定的 chain-gang 依赖，复查中性结算项目包的实际 WASM 调用与完整 Script 执行，作为 #205／#206 的对照。关口 C 所需的 Coloroot WASM 模块和对应回执是新增验收件。[环境和依赖](../../../docs/project-contracts.zh-CN.md#做一次构造测试)

```sh
export PYTHONPATH=src:.
python -m unittest projects.coloroot.protocol.test_constructor
python tools/build_project_contract.py workflow-examples workspace/coloroot-neutral --verify
```

[历史 CR03 构建与复验命令](../acceptance/README.md#historical-cr03-wasm-template-check) 使用归档项目 ABI `4thgraph.project-contract/1`。2026-12-06 用 4thGraph 0.2.7 和 Go 1.25.14 两次独立构建，`template.script`、`template.asm`、`holder.wasm`、夹具及 manifest 逐字节一致。CR03 的 `scriptCode` 为 `7b163787ed4de8cfdbc0acfbde0c66ea30a841fecd0ebada0cf4c9e32ba285fa`，manifest 为 `73dc323fa00b10cef5c07b99fcddab177193f71407063c6a0731c3894f3e4a67`。14 项模板测试通过，含完整 `TxOut` 字节比对。实测见证入口返回 `UnsupportedPath`。当前 Foundry 的双协议构锁和识别见[验收记录](foundry-charter-alignment.zh-CN.md#当前模板交集实跑)。

源码和编译成果分别导出。从源码 ZIP 和固定工具链重建的五个文件与编译 ZIP 逐字节一致。另在只有通用 4thGraph 宿主、Node WASI、编译 ZIP 和归档发行交易原文的目录运行模板验收，14 项全部通过。编译包继续使用原批准清单摘要。 [分离交付和验收命令](../acceptance/README.md#separate-source-and-compiled-delivery)

## 交易角色和拒绝用例

| 场景 | 实际输入顺序 | 输出和权限 |
| --- | --- | --- |
| 发行 | `vin 0` 为本地认可的发行锚，`vin 1` 为普通 P2PKH 赞助输入 | 发行者授权锚，赞助者授权自己的 BSV。`vout 0` 为 10,000 染色聪，按策略附普通找零。现有锚为 P2PKH，固定供给和发行位置由协议预检及基础溯源关系复核 |
| `1→1` | `vin 0` 为代币，`vin 1` 为赞助，`vin 2` 为零聪验证器 | 实际持有人授权，`vout 0` 为全额代币，按需追加指定赞助锁的普通找零。收款方从该出点另签一笔 |
| `1→2` | `vin 0` 为代币，`vin 1` 为赞助，`vin 2` 为零聪验证器 | 两个有序代币输出分别为 4,000 和 6,000 染色聪，分别核验金额、公钥与精确出点。可追加普通赞助找零 |
| `2→1` | `vin 0`、`vin 1` 为分别经真实转账取得的两个代币出点，`vin 2` 为赞助，`vin 3` 为零聪验证器 | 两个实际持有人分别授权。两枚父币同属一发行锚和规则，`vout 0` 合计 10,000 染色聪，按需追加普通赞助找零 |

每个 `prepare_spend` 材料绑定同一候选的完整有序输入和输出、实际 `vin`、真实父 TxOut、有效 `scriptCode`、签名模式及摘要。组装只把获准见证写入对应 `vin`，签后原文的 `txid` 再用于收据。转账先从真实前序归类，再分别计算 `Σ染色输入 = Σ染色输出` 和 `链上手续费 = Σ输入聪 − Σ输出聪`。赞助与验证器贡献零染色聪。验证器为零聪时，手续费等于赞助输入减普通赞助找零。CR02 每笔使用对应的真实验证器资金输出。CR03 核对获准批次交易和最后一个实际 `vin` 的 `vout 0–5`，每槽只能用一次。[CR02 合约](../forth/settlement.fth) · [CR03 合约](../forth/settlement-batch.fth)

多输入关口需要一份 Forth 交易关系声明，将这些角色、实际槽位、断言及证明声明映射到编译产物和回执。现有逻辑合约入口可先检查角色和数量端口，实际出点与签名绑定仍须由选定后端执行。[逻辑合约编译边界](../../../docs/language/contract-cpn.zh-CN.md)

测试逐一改动真实输入或收据。至少覆盖错误和重复出点、输入换序、异锚或异规则但金额及模板形状相同、赞助和代币角色互换、缺少任一实际父证据、签错持有人或赞助者、套用其他候选的签名、增加一染色聪、附加代币输出、输出换序或改一个字节、错找零锁，以及错误或已用的验证器槽。收款端另测错误 `vout`、不同出点的真实同额收据和未经批准的证明镜像。每个回执记录拒绝检查、涉及的实际 `vin`／`vout` 和执行层。已经花费的槽由链状态和实际输入执行判定。[归档 Script 对照](../versions/v0.1.3/covenant-controls.json) · [归档续证拒绝](../versions/v0.1.3/renewal-guard-checks.json)

## CR04 管理关口

| 检查 | 实际位置 | 本地结果 |
| --- | --- | --- |
| 冻结、解冻 | 管理者签 `vin 0`。从发行 `vout 0` 冻结，再用该真实后继 `vout 0` 解冻。两个动作均保留持有人、规则和 10,000 染色聪，`vin 1` 各付 1,000 聪 | Foundry 原生 `prepare`、`assemble` 和精确输出识别通过。固定版 chain-gang 核对完整输入，BSV Node 1.2.3 `verifyscript` 三个输入全部通过 |
| 当前交易证明 | 同一候选的 Groth16 签名视图由 `vin 2` 执行验证 | 两份新证明经 snarkjs 和完整输入复验。组装拒绝旧公开信号。用本笔公开信号携带旧证明包时，BSV Node 在 `vin 2` 拒绝 |
| 管理约束 | `vin 0` 验管理者、状态、同持有人、同锚同规则、等额和全部输出。冻结币走普通转移在其代币输入拒绝 | 独立签名型伴随夹具覆盖冻结、解冻和解冻后持有人付款，并单独隔离 10 个脚本拒绝用例 |

2026-12-06 本地回放中两笔真实证明管理交易各 43,938 B，证明推送各 1,251 B。使用测试设置参数，父资金为离线夹具。费用数据来自真实输入和输出的聪差。入块、矿工接纳、CR04 递归收据与当前花费观察另行验收。销毁和没收继续由 #302 跟踪。 [复现命令](../acceptance/README.md#cr04-foundry-management) · [#302](https://github.com/linzhm/4thGraph/issues/302)

## 同一 CR04 发行的验收

| 验收 | 条件和证据 |
| --- | --- |
| 发行至解冻 | Foundry 按同一批准配置装配发行、拆分、两路独立转付、异父合并、冻结、解冻。每笔交给固定版 chain-gang 和 BSV Node 复验，实际输入由隔离节点资金提供。七笔分别在 regtest 高度 106–112 入块。每次结算独立耗用一个验证器槽 |
| 递归收款 | 从已确认的合并输出生成有界基础收据，由冻结交易消费该收据，再由解冻交易消费冻结收据。冷钱包使用独立批准的镜像、精确出点和采用链的包含证据。收款后立即准备已验证的前序收据，待用户选定下一笔后再固定签名和结算证明。另支持从发行起逐跳续证 |
| 槽耗尽 | 在同一个节点链尖观察实际花费。解冻输出仍为未花费 UTXO，六个固定验证器输出均已由真实交易花费，因此下一笔无法分配获准槽 |
| 可补充验证器 | CR05 在 Forth 中固定验证器锁字段摘要。每笔从实际最后一个 `vin` 打开对应原始父交易，核对零聪和完整锁字段。签名型夹具覆盖八笔沿用同一 CR05 身份的结算，含异父合并后继续付款。两个独立引擎均执行全部输入，错误父原文、错误锁、非零聪等各自拒绝 |

同一 regtest 发行的 RISC Zero 基础收据为 223,290 B。Foundry 冷钱包在固定链尖 112 下验证发行输出，得到 7 次确认，额外祖先读取数为零，并可直接复用验真收据。此回执的当前花费状态仍由单独的链尖观察提供。

CR05 的 `scriptCode` 为 15,797 B。另用真实 Groth16 锁构造并复验七笔独立准备交易，使用第七个出点实测一笔 `1→1` 的完整 Script。该支付为 333,181 B，验证器父交易为 283,113 B，证明推送为 1,251 B。此用例使用合成起始代币，入块和溯源另行验收。旧 CR04 的槽由原批次 `txid:vout` 固定，发行后花完便无法切换到另一批。 [入块与递归复现](../acceptance/README.md#cr04-lifecycle-and-recursive-receipts) · [CR05 复验](../acceptance/README.md#cr05-fresh-verifier-control)

## Forth、宿主与 Token Foundry 的边界

| 组件 | 本次验收职责 |
| --- | --- |
| Forth 与编译器 | Forth 定义 Coloroot 的字段、角色顺序、数量规则和脚本构造。4thGraph 提供通用字节及 ForkID 绑定词，输出可审查的 Script、ASM 和 WASM 模板套件。结算主体经普通 Forth 编译入口下沉，栈深前缀也由 Forth 构造词生成。[参考编译入口](../protocol/token.py) |
| Coloroot Python 参考适配 | 读取本机批准的配置、解析原始交易、传入真实字段，调用 4thGraph 或已批准制品。测试读取归档原文及签名进行独立回放。用实际 WASM 调用判定关口 C。[本地验收入口](../acceptance/README.md) |
| Token Foundry | 共用角色化构造、签名材料传递、组装和收款证据入口。由宿主负责密钥、签名、证明运行、存储与链连接，委托 Coloroot 实现判断策略。当前 `4thgraph.project-contract/1` 对一个选定 `vin` 返回一份 `Prepared` 和一份解锁脚本。关口 D 要验证多输入协调能在同一候选下绑定全部角色，识别漏签、串签及跨候选拼接。先验收中性多输入夹具，再固定共用宿主编排或版本化接口。[ABI](../../../docs/project-contracts.zh-CN.md#标准逻辑接口) · [Token Foundry](https://github.com/linzhm/4thGraph/issues/283) |
| SPV Token 证明组件 | 当前交易的 Groth16 结算证明服务于验证器 `vin`。RISC Zero 基础收据和递归收据认证目标出点的发行溯源，续证按实际代币 `vin` 验证一份或两份父收据。验证者从本地批准镜像和采用的有效链取得信任依据。[证明复现](../acceptance/replay/lineage.md) |

## 证据分级

- **归档重放**记录历史交易和出证版本。CR03 v0.1.3 提供拆分、两路转付和异父合并，结算用满六槽。CR03 v0.1.4 是另一组五次同形 `1→1` 续证。两组各有自己的发行和 profile。归档冷重放命令见 [验收入口](../acceptance/README.md)。[合并回执](../versions/v0.1.3/lineage-evidence.json) · [连续付款回执](../versions/v0.1.4/lineage-evidence.json)
- **新交易与新证明**记录本轮新发行锚、真实前序、签后出点和独立钱包结果。同一 CR03 批次先规划未用槽位。单一发行下的流程若计划连续结算六笔以上，从发行起选用可为每笔设置验证器资金输出的 CR02。冷收款端以本笔原文、证明和包含证据验真，从空缓存开始，读取祖先交易数应为零。归档交易固定路径的重新出证另行记录。[续证流程](../acceptance/replay/lineage.md)
- **链状态**分别记录协议和溯源结果、Script 复验引擎及结果、regtest 包含和确认、以及对应采用链尖的当前花费观察。缺少链尖上的花费证据时记 `unknown`。当前观察记录所用区块哈希及高度，遇到链尖变化重新观察。固定版 chain-gang 的脚本通过记录为复验，BSV Node 的包含证据附真实区块及交易开口。[链状态定义](spec.zh-CN.md#已确认输出的-zk-溯源)

## 代码复核后的发行关口

CR03 和 CR04 是每个发行配置最多六次结算的归档配置。转账、冻结和解冻均使用同一组一次性槽。CR04 归档同时观察到解冻后代币仍未花费、六个槽全部用尽。钱包的链尖花费状态与可用验证器槽分别记录。下一版的验收从新发行开始，包含使用两个不同新验证器出点的连续转手、空缓存续证和异父合并。CR05–CR07 的新验证器出点已经过链上结算复验；当前 RISC Zero 镜像的支持范围为 CR02–CR04。 [CR04 回放](../acceptance/README.md#cr04-lifecycle-and-recursive-receipts) · [CR05／CR06 入块对照](../experiments/cr05-performance/README.md) · [CR07 对照](../experiments/cr06-sponsor-check/README.md)

链上业务验收以 Forth 对实际输入、持有人授权、守恒及有序输出的检查为准。当前 Groth16 伴随程序约束本笔结算的策略和 ForkID 视图，持有者之外还需要固定验证器签名方。该依赖只作为已记录的实验配置。下一版先评估仅由持有人与普通费用赞助者授权的原生结算，以及独立、可在收款时准备的递归溯源。发行前须真实入块并通过上述连续续证；现有配置继续按其各自的锁和获准镜像进行归档复现。 [结算视图电路](../acceptance/replay/proof/colorroot_spend_view.circom) · [递归关系](../acceptance/replay/lineage_guest/src/renewal.rs)

入块前先用本机批准的链上下文和固定的独立引擎复验全部实际输入，材料未齐或复验失败时不调度 prover。输入预检只提供待确认出证的依据，确认发布须重新验证本笔包含和证明，当前可用性取自同链尖的花费观察。钱包服务还需按同一精确出点调度，限制并发与重试；归档执行器覆盖单个作业。 [入块前复验](../acceptance/README.md#start-receipt-work-before-choosing-a-spend)
