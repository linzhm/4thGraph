# 持有人转让和续期的本地交互式 regtest

此工具让四个角色在一条隔离的 BSV regtest 链上操作 `pay.mo` 的控制权交接或续期。
它使用公开的测试私钥、固定测试买方和模拟 UTC。
界面是标准输入和输出上的逐行 JSON；每个阶段启动三家独立的本机 Overlay 进程，
停止上一阶段的进程并按新选定视图重新准备证明。它不演示跨运营商网络或 Gossip。

按照 [统一解析本地环境](overlay-resolution-reference.md#复跑) 准备固定
4thGraph checkout、经独立批准的两个 namespace manifest 和摘要、Zone WASM、原生工具、
Overlay 依赖及 Apple Container。启动：

```sh
uv run --no-project --python 3.12 \
  --with-requirements "$YNS_4THGRAPH_CHECKOUT/tools/requirements-chronicle.txt" \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python fourthgraph/namespace/holder_transfer_regtest.py \
  --fourthgraph "$YNS_4THGRAPH_CHECKOUT" --native "$YNS_OFFCHAIN_NATIVE" \
  --zone-manifest "$YNS_OFFCHAIN_MANIFEST" --zone-manifest-sha256 "$YNS_OFFCHAIN_MANIFEST_SHA256"
```

默认流程为转让。为启动命令追加 `--flow renew` 可改为续期。

进程先输出 `started`、临时目录、节点名称和 H114 的 `view`。之后一行一条命令：

```json
{"role":"root","action":"verify"}
{"role":"holder","action":"inspect"}
{"role":"visitor","action":"resolve","name":"api.pay.mo","kind":"A"}
{"role":"server","action":"inspect"}
{"role":"holder","action":"transfer"}
```

最后一条只请求展示候选。4thGraph 从实际旧 Lease 与资金交易构造未签交易，
事件包含候选字节及 SHA-256、两个真实输入、owner 签名摘要、持有人、Zone 根、
代际、租期和费用。核对后，以输出的 `candidate_id` 替换下行占位符：

```json
{"role":"holder","action":"approve","candidate_id":"<输出的 candidate_id>"}
```

拒绝可发 `{"role":"holder","action":"decline"}`，错误摘要不会触发签名。
确认后，测试 owner 和资金签名回调为该候选构建见证，节点确认新 Lease。
H115 事件展示新控制出点和持有人；工具核验旧持有人授权被拒绝，未提供新授权时
访问者得到 `evidence_unavailable`。该中间状态表明可能发生解析空窗。

要让预设的新测试持有人更换签名 Zone 策略，先发：

```json
{"role":"holder","action":"update_policy"}
```

再次核对并批准新的 `candidate_id`，节点确认 UPDATE 后进入 H116；从任一阶段
均可使用相同的角色查询，最后用 `{"action":"stop"}` 清理并退出。
候选摘要是对未签交易的审核标识，不是最终带见证交易的 txid；确认后的
`view.control_outpoint` 给出实际后继。

## 续期和恢复解析

在 `--flow renew` 中，使用 `{"role":"holder","action":"renew"}` 查看续期候选，
再以同样的候选摘要批准流程确认。候选展示实际 Lease 及资金出点、新旧到期高度、
续费金额和收款脚本、交易费及续期后的有效到期高度。现有 4thGraph 固定夹具将
`pay.mo` 的 Lease 延长 20 块，支付 5,000 聪，保留同一代、持有人与链上 Zone。
本场景父域 `mo` 仍较早到期，子 Lease 的延长不会改变委派的有效截止。

在 H115 的新视图中，旧签名 Zone 授权因绑定旧出点而失效。工具另行验证该授权在
H114 的原批准视图中仍成立。H115 此时查询得到 `evidence_unavailable`。
发送 `{"role":"holder","action":"republish"}` 后，同一测试持有人为新控制出点签发授权
并将签名快照导入三家本机服务。这一步保持 H115 和链上 Zone 策略。
随后以 `{"role":"visitor","action":"resolve","compare_sources":true}` 在同一批准视图核验
三份证据，得到 `api.pay.mo A`。再次普通查询可命中缓存。

一次 BSV v1.2.3 regtest 回放中，续期确认将子 Lease 的到期高度从 210 改为 230，
父域委派仍在 210 到期。重新发布后，H115 查询验证三家服务的记录证据，成功请求与响应
分别为 784 B 和 130,857 B，包含一次提供路由证明的响应。紧接着的缓存命中没有请求。
这些字节只覆盖该动作的成功 BRC-24 请求与响应正文。

续期流程也可以在下方 smoke 命令追加 `--flow renew` 自动验收。它测正常到期前续期、
显式签名授权及重新发布。生产续期规则、严格的链上截止和过期回收由
#9 (legacy issue #9) 与 #16 (legacy issue #16) 跟踪。

每个角色返回的 `traffic` 记录该动作通过本机 SDK 的 BRC-24 请求及响应字节。
统计只保留当前动作的成功响应；无论动作成功或失败，输出后都会清空。演示固定三个来源，
单动作最多允许 32 次取证尝试（失败也计数）；这不是 SDK 接收或解码字节的上限。
失败或超时尝试可能已经收发的请求与响应字节不计入展示值。
这不是完整网络成本：链视图引导、WASM 和验证器安装、HTTP/TLS、出证和其他进程
开销另计。相同选定视图的记录缓存可以零网络命中；缓存不能证明没有共同遗漏。

临时目录、节点和服务只在当前进程生存期内存在。正常 `stop`、拒绝或输入结束会
清理；中断发生在广播期间时结果可能不确定，不会自动重签或重播。异常终止或主机故障
可能需要检查并清理启动时输出的唯一节点名称；临时夹具销毁后不能继续恢复。生产
使用需要持久操作、外部钱包授权、确认策略、独立选链、链重组、付款交易和跨运营商
恢复，均不由本工具证明。现有 Lease 的严格续期截止仍未完成。

可用 [smoke_holder_transfer_cli.py](../tests/smoke_holder_transfer_cli.py) 在同一环境
自动执行四角色查询、错误摘要拒绝、两次批准和 H115/H116 检查；它只使用公开测试密钥。

```sh
uv run --no-project --python 3.12 \
  --with-requirements "$YNS_4THGRAPH_CHECKOUT/tools/requirements-chronicle.txt" \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python tests/smoke_holder_transfer_cli.py \
  --fourthgraph "$YNS_4THGRAPH_CHECKOUT" --native "$YNS_OFFCHAIN_NATIVE" \
  --zone-manifest "$YNS_OFFCHAIN_MANIFEST" --zone-manifest-sha256 "$YNS_OFFCHAIN_MANIFEST_SHA256"
```
