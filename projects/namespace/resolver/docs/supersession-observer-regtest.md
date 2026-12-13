# 观察器的三服务本地 regtest 回放

该手动 smoke 运行隔离的 Apple Container BSV regtest 节点、真实 Zone WASM、持久签名器和三个本地 Overlay 进程。使用公开测试密钥，不能用于真实资产。它测试维护观察器与既有组件的接线，不代表生产部署或跨运营商验收。

按[统一解析本地环境](overlay-resolution-reference.md#复跑)准备固定 4thGraph checkout、namespace 清单及其批准摘要、原生工具、Zone WASM 与 Overlay 依赖，然后运行：

```sh
uv run --no-project --python 3.12 \
  --with-requirements "$YNS_4THGRAPH_CHECKOUT/tools/requirements-chronicle.txt" \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python tests/smoke_supersession_regtest.py \
  --fourthgraph "$YNS_4THGRAPH_CHECKOUT" --native "$YNS_OFFCHAIN_NATIVE" \
  --zone-manifest "$YNS_OFFCHAIN_MANIFEST" --zone-manifest-sha256 "$YNS_OFFCHAIN_MANIFEST_SHA256" \
  --online-resolution
```

脚本正常退出时清理节点、Overlay 和私有目录。SIGTERM 采用协作式停止：信号只设置停止标志，在已创建资源的清理回调注册后、受控操作返回的安全检查点退出；首次回调前可能需要等待节点启动及交易回放，响应不是即时的。SIGKILL、进程崩溃或宿主崩溃不保证执行清理，必须由操作方检查残留。先用真实 signer 和 WASM 将 A 签为 S2、持久写入 outbox，但不向其目标交付；再以同一 signer 的 S2 为基线签出独立的 B=S3。模拟另一获授权发布者的行为会绕过正常单一 updater/outbox 写入口；测试通过本机 SQLite 对目标执行受验证的条件导入，不是远程发布接口。

脚本逐项检查：B 仅到镜像时不能标记 A；错误来源与实际目标进程离线时不标记；B 被原目标接收后，宿主认证失败不标记，合法本地会话经实际 BRC-24 inventory 和 archive 得到并验证 B 后记录观察。一个新的 Python 进程在禁止网络的情况下按同一 ID 读取 `historical_observation`，其验证级别为 `integrity_only`。

随后脚本停止目标服务，将该测试目标的 SQLite 备份恢复为 S1 并重启同配置服务，实际查询确认当前目标确实回退；原有观察仍只是历史记录，outbox 不重新发送被观察为 superseded 的 A。这个本地存储恢复故障不代表一次 BSV 重组，也不能证明过去的目标现在仍提供 B。

`--online-resolution` 额外在原目标与旧服务仍持有 S1、镜像持有 S3 时调用实际 `YnsClient.resolve`：冷查多源对照应取得 S3，同视图查询应命中缓存且不发网络请求，强制对照重新取证；单源优先刷新应跳过已知较旧状态并从镜像取得 S3。它还对单来源服务器视角计数，要求只向指定服务发送一次 route 和一次 record。这里明确使用固定模拟 UTC=1004 和固定单调时间，不是授时、视图年龄或真实重组验收。

会话使用调用方固定的 origin 到 `127.0.0.1:port` 映射，记录两次请求和响应，检查固定配置摘要、目标 listener PID、精确 reference 与字节。它假设本机操作系统、fixture 目录及本地进程受控，没有恶意同用户抢占或并发重绑定。两次 lookup 分别启动 Node SDK 进程，既不是同一经过认证的网络连接，也不是对远程运营商的密码学回执。记录中的本地会话信息只是该假设下的观察证据。

输出分别记录 BRC-24 的 request/response 字节及墙上耗时，链视图获取与初始化不包含其中。观察器对 archive 字段的 700 KiB 检查不构成底层 SDK 或进程输出的端到端传输上限。
