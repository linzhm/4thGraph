# 三服务签名 Zone 恢复反例

这个手动 smoke 使用真实隔离 BSV regtest、固定链视图、真实 Zone WASM、持久 signer/outbox 和三个本地 Overlay 进程。它仅使用公开测试密钥，主动绕过正常的单一 updater/outbox 写入约束，模拟另一个获授权的发布者通过同一个 signer 签署 S2；它对本机测试 SQLite 存储执行受验证的导入。它不测试远程写入接口，也不是生产部署或跨运营商验收。

按照 [统一解析本地环境](overlay-resolution-reference.md#复跑) 准备并批准固定 4thGraph checkout、两个 namespace 清单、原生工具、Zone WASM 和 Overlay 包，保留其中的环境变量。先在隔离工作树启动全新演示，要求允许至少两次 worker 重启：

```sh
uv run --no-project --python 3.12 \
  --with-requirements "$YNS_4THGRAPH_CHECKOUT/tools/requirements-chronicle.txt" \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python fourthgraph/namespace/role_demo_regtest.py \
  --fourthgraph "$YNS_4THGRAPH_CHECKOUT" --native "$YNS_OFFCHAIN_NATIVE" \
  --zone-manifest "$YNS_OFFCHAIN_MANIFEST" --zone-manifest-sha256 "$YNS_OFFCHAIN_MANIFEST_SHA256" \
  --enable-test-updates --worker-restarts 2 --port 8769
```

等待打印回环地址，另开终端执行：

```sh
uv run --no-project --python 3.12 \
  --with-requirements "$YNS_4THGRAPH_CHECKOUT/tools/requirements-chronicle.txt" \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python tests/smoke_three_service_adversarial.py --url http://127.0.0.1:8769
```

脚本会改变测试 Zone 并杀死 worker 两次；不要对真实密钥或其他环境运行。它先检查监听 worker 属于当前 checkout 和显式启用重启的 runner、私有目录及 sidecar 权限和摘要、固定 regtest chain、三个独立回环 Overlay 的实际进程、该私有目录挂载的指定 Apple Container BSV Node 镜像及公开测试 agent 公钥。它验证整轮使用同一节点、三个 Overlay、sidecar 和 signer/outbox 数据库。

验证按顺序覆盖：

1. 在 S1 上取得并持久化待签意图 A；使用同一个真实 signer、WASM 和公开测试密钥合法签出 S2，但让来源和镜像均继续提供 S1，确认新预览拒绝 signer 超前。
2. 将该 S2 导入镜像，并经镜像实际 BRC-24 取证；确认来源仍提供 S1，且新预览拒绝镜像超前。
3. 用原 S1 基线将同一 S2 条件导入来源，重启 worker，确认持久 A 因基线过期而不得签发 S3；检查 signer 中 A 不存在且最大序号仍为 2。通过原有 cancel 和 signer fence 将 A 标为 abandoned，保留其历史。
4. 预览另一操作 C；使用测试方持有的 SQLite 写锁精确控制中断位置，在真实 signer 已提交 S3 而 outbox 尚未保存归档时终止 worker。重启后用相同 ID 恢复，并比较新归档的签名快照与 signer 原始持久字节；再次重试须得到同一归档引用。

脚本打印每个拒绝的 HTTP 状态、S1/S2/S3 引用、被测 ID 和最终 PASS。运行后按 Ctrl-C 停止 runner；runner 停止会删除该轮私有目录与数据，不等于 worker 重启。失败时保留实际错误，不把运行中断或缺少依赖记作通过。
