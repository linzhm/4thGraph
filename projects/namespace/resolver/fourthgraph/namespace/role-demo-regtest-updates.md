# 本地 regtest 签名 Zone 更新

`role_demo_regtest.py` 默认维持只读模式。加 `--enable-test-updates` 才启用更新：测试夹具固定 `api.pay.mo A`、当前授权、独立批准的 H114 视图与模拟 UTC，以及固定的 `new` 来源和 `mirror` 镜像。它使用公开的隔离测试密钥，不是生产钱包；页面角色不是身份认证。不能用该夹具管理真实资金或真实密钥。

按照 [统一解析环境](../../docs/overlay-resolution-reference.md#复跑) 准备固定 4thGraph checkout、两个 namespace 清单及其摘要、Zone WASM 和原生工具，并设置该文中的环境变量。在此基础上运行：

```sh
uv run --no-project --python 3.12 \
  --with-requirements "$YNS_4THGRAPH_CHECKOUT/tools/requirements-chronicle.txt" \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python fourthgraph/namespace/role_demo_regtest.py \
  --fourthgraph "$YNS_4THGRAPH_CHECKOUT" --native "$YNS_OFFCHAIN_NATIVE" \
  --zone-manifest "$YNS_OFFCHAIN_MANIFEST" --zone-manifest-sha256 "$YNS_OFFCHAIN_MANIFEST_SHA256" \
  --enable-test-updates --port 8769
```

等待输出 `http://127.0.0.1:8769`。另开终端执行下面的 smoke；该操作会改变这一轮临时夹具的记录，因此需要刚启动、仍为 `.57` 的新一轮：

```sh
python3 tests/smoke_role_demo_update.py --url http://127.0.0.1:8769
```

脚本先核验根和持有人，再以受保护的在线入口对比三个来源并解析 S1 `.57`，确认后续访问命中缓存；之后预览、确认 `.58`，由访问者对比来源并验出 S2 及缓存命中，拒绝基于旧归档的另一个预览，重复确认同一操作，核验来源 S2、拒绝落后镜像，再由镜像通过 BRC-24 拉取来源完整归档并独立核验，检查重复同步和最终镜像。时钟与视图是冻结的模拟夹具，不验证真实授时和选链。操作后 Ctrl-C 清理临时节点、服务和私有目录。接口测试可运行：

```sh
uv run --no-project --python 3.12 \
  --with-requirements "$YNS_4THGRAPH_CHECKOUT/tools/requirements-chronicle.txt" \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python -m unittest discover -s tests -p test_role_demo_regtest_runner.py -v
```

runner 的临时目录为 0700。sidecar 配置文件为 0600，固定及校验各配置摘要、来源、镜像与本地路径；它不含私钥。单独的 worker 使用测试私钥及前一快照所用的同一持久 signer SQLite，另用 outbox SQLite 和锁。预览不签名，确认后来源接受更新是对**本机来源的 SQLite 归档导入**；服务随后通过自己的 Overlay 读取该归档。镜像经 BRC-24 从来源拉取归档，再由本机镜像存储核验和导入；这里没有远程写入接口、节点广播、链上 Zone 更新或三家真实运营商验收。

视图和 UTC 不自动推进；即使独立节点仍运行，页面也不会追踪新区块或实时时钟。预览和确认均要求来源与镜像可读取；镜像落后可继续，镜像已知更高序号、同序冲突或本地 signer 已知更高版本时停止。条件检查只覆盖这些配置的来源与共享 signer；客户端持久记录已观察过的签名序号，但不能发现全部来源共同遗漏的、更高序号的快照。服务不可用、证据不足或认证失败时不会当作成功。

已知预览在入队前过期或来源基准变化时，接口返回 `409 preview_stale`，页面可重新预览。网络故障、未知 ID 和其他结果不明的失败不会被当作未执行。持有人页面可列出同一授权范围的持久操作，核对完整意图后按原 ID 重试；未存档操作可请求签名器屏障。历史投递状态与当前来源读回分别展示，空列表不能证明没有发生过操作。内存预览随 worker 重启消失，已签快照不能被取消撤回；受条件检查阻塞的操作可能需要进一步处理。

演示目录和 SQLite 状态只在本次 runner 生命周期内保留。可显式为测试更新模式设置有限的 `--worker-restarts`，在相同临时环境中重启 worker；整个 runner 退出后仍会清理目录，不提供跨演示重启或生产恢复保证。远程 signer 身份认证、共享持久状态及真实用户授权不由此测试界面提供。

要复跑 worker 中断恢复验收，先用上面的命令另起一个全新演示，并在 `--enable-test-updates` 后追加 `--worker-restarts 3`。在另一终端执行：

```sh
python3 tests/smoke_role_demo_restart.py --url http://127.0.0.1:8769
```

该脚本会核对本 checkout 的测试 worker 和私有夹具，然后三次终止该 worker：分别检查已投递操作、已提交签名但归档未提交，以及尚未签名的操作如何在同一测试环境中恢复或安全封口。它会修改临时 Zone；完成后停止 runner 以清理整个环境。
