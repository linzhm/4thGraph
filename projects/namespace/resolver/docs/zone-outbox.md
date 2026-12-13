# 签名 Zone 的本地发布 outbox

`python/yns_zone_outbox.py` 提供无网络的发布状态机。它不选择链视图、读取密钥、验证签名或确定 UTC；这些判断由调用方注入的回调完成。回调必须显式返回 `True` 才算通过，异常或其他返回值均阻止继续。完整生产钱包、在线服务及签名器连接不属于此实现。

## 流程和边界

1. `ZoneOutbox.create(path)` 在不覆盖现有文件的前提下创建 SQLite 状态；应用重启用 `ZoneOutbox(path)` 打开原数据库。放在仅发布进程能访问的私有目录；意图和 Zone 记录以明文保存，不要放私钥。备份须包含最新已提交状态，旧备份不能保证操作不重放。
2. 调用 `enqueue(scope, publication_id, intent, destinations, authorize=...)`。`scope` 是认证授权流的 32 字节小写十六进制摘要，`publication_id` 是此次操作持久的 16 字节小写十六进制标识。意图包括完整 `authorization`、`records`、`zone_root`、`not_before`、`not_after`、`ttl`、`context`、`policy_value` 和 `owner_hash160`。目标仅是调用方选定的标识，本模块不会解析或访问它。调用者在 `authorize` 内审核完整意图、控制出点、链视图、签名授权与时间，并确认 scope；返回 `True` 后以单事务保存规范化意图和目标。
3. `prepare(..., signer_contract=..., authorize=..., sign=..., verify=...)` 再次检查授权，并调用 `sign(scope, publication_id, intent)`。`signer_contract` 必须明确声明 `durable_idempotency` 和 `exclusive_scope_writer` 均为 `True`，不接受无法作此保证的适配器。该声明是部署方的前提，不是代码证明；部署方须确保同 scope 的所有签发都经这份共享 outbox，且 signer 对同 ID 持久返回相同快照。调用方适配持久 `SnapshotSigner.prepare(..., publication_id=...)`。outbox 组装 `{authorization, snapshot, records}`，`verify(scope, intent, archive)` 必须验证所有内容及记录根后才会将精确归档和摘要存入 outbox 的事务。已保存的归档在返回前也重新验证。
4. `deliver(..., destination, authorize=..., verify=..., send=..., verify_receipt=...)` 每次重新检查权属、时间与归档。`send(destination, archive_bytes)` 由外部实现；回执沿用 `SignedOverlayBackend.run('import', ...)` 返回的 `{status, reference}` 结构，后者包含 `object_digest` 和 `size`。状态必须为 `accepted` 或 `duplicate`，摘要与大小必须匹配确切字节；`verify_receipt(destination, receipt, digest, size)` 还须独立认证该目标的回执，确认它代表所需的实际接纳。仅满足这些条件后目标才标记完成。`rollback`、`conflict`、超时或无法认证的回执都不标记成功。
5. 重启后以 `pending(cursor=None, limit=50)` 扫描待处理项。返回字典包含 `items` 和 `next_cursor`；**必须以 `next_cursor is None` 判断扫描结束**，即使某页 `items=[]`，它也可能全部是已观察取代的历史，后续页仍可能有待处理项。游标按实际扫描的 scope、ID 和目标推进，每页使用独立读快照，并发插入游标之前的项目需要从头重扫。每页对已观察取代的 A/B 进行本地完整性检查；页级字节预算只允许在已完整检查的项目后截页，超出单项上限或证据损坏时直接报错，不能跳过。相同 B 在单页只读取并哈希一次。

待处理 `state` 中，`queued` 或 `signing` 可重新授权并调用 `prepare`，`canceling` 须重试 `cancel`，`ready` 可重新核验并调用 `deliver`。`abandoned` 不在待投递列表中，状态和屏障回执仍可通过 `status` 查询。同一 ID 处于 `canceling` 或 `abandoned` 时再入队会明确失败，不能复用它代表新操作。通知丢失可导致重复发送，接收方需对相同字节幂等；这不是恰好一次投递。镜像应独立执行现有 `reconcile` 并验证其接收结果。

同一 scope 和 publication ID 的意图和目的地集合不可变。新操作即使恢复旧的 Zone 内容也应有新 ID；相同 ID 的重试不得更换意图。outbox 在同一 SQLite 事务中限制每个 scope 同时只有一个尚未存档的签名意图；必须先保存该归档才能接纳下一意图，标识排序不会决定签发顺序。outbox 用两个数据库时，先提交意图，再调用 signer，再保存归档：**不存在跨库原子事务**。signer 成功、outbox 尚未保存时，恢复依靠 signer 对同一 ID 的持久幂等。多进程同一操作可能并发调用 signer，因此 signer 必须串行分配并稳定返回同一份签名；若返回不同归档，outbox 拒绝。

更新已有 Zone 时，调用者可在 `enqueue` 的 `baseline` 参数中提供已批准来源的完整引用：`scope`、`domain`、`target`、`height`、`sequence`、`snapshot_digest`、`object_digest`、`size` 和 `source`。`source` 必须在目标集合中。outbox 将其纳入相同事务保存的规范化意图；同一 ID 重试不得改变或省略该基准，重启后可通过 `read_intent` 读取。回调收到的意图也包含该基准。这里仅验证字段形状和 scope，**不会验证引用、链视图或当前性**；调用方须独立验证，并在 signer 和来源导入时分别执行原子条件检查。未提供 baseline 的调用仍是无条件意图，不应用作声称具备条件更新保护的路径。

未存档意图可以通过 `cancel(scope, publication_id, authenticate=..., fence=..., verify_fence=...)` 取消。`authenticate(scope, intent)` 必须独立授权取消，**不能因记录 UTC 已过期而自动拒绝或自动允许**。outbox 先持久标为 `canceling` 并继续阻塞该 scope，然后请求受信 signer 的持久屏障。`fence(scope, publication_id, intent)` 可适配 `SnapshotSigner.fence`；`verify_fence(scope, publication_id, intent, receipt)` 必须认证实际 signer 身份及其持久屏障，并确认它与当前 signer 的序号状态处于同一可信存储。收到匹配 scope、publication ID 的经认证回执后才会标为 `abandoned`，允许下一意图。回执中的 `signed_sequence` 表示此屏障前是否已经签出，不能撤销已产生的签名。

若屏障请求超时、进程崩溃、回执验证失败或 signer 不支持 fence，状态维持 `canceling` 并继续阻塞。恢复后以相同参数重试，不能通过删除数据库解除。归档在提交前必须仍处于 `signing`，所以取消已开始后迟到的签名响应无法复活归档；同一个 signer 数据库上的屏障也拒绝尚未开始签名的迟到请求。该保证依赖受信 signer 的持久幂等、屏障和 scope 独占写入前提；回调自称成功本身不证明它真实执行。已存档的签名不能使用此取消接口撤回，已经发布的内容也不受影响。

此版本更改了 outbox SQLite 表结构，先前版本数据库没有自动迁移；不能丢弃或覆盖旧数据库来规避持久状态，已有状态的迁移需单独设计和验证。已经签名的旧归档延迟投递时，接收端的水位规则可以阻止向已观察到新序号的接收方回退；它不证明所有服务都已收到更新。

## 历史取代观察

`observe_supersession` 是实验接口。调用方提供来自 A 的原目标的完整 B 归档、目标与固定视图的引用、观测 UTC 区间及回执材料，并注入 `verify_old`、`verify_new` 和 `authenticate_target`。前两个回调须独立核验 A/B 的授权、签名、记录根和适用的历史/当前视图与 UTC；第三个须认证原目标确实在该次观察中提供这些精确字节。调用方不能把另一镜像、未认证的自报 reference 或缓存冒充目标回读。接口另外检查实际归档正文对应的协议快照摘要、A/B 的 scope、目标、view、大小和 digest，要求 B 序号严格更高。B 可以来自其他发布者。

证据在 SQLite 写事务外取得与验证；事务内重新核对持久 A 和目标，再原子保存观察、其规范字节摘要及 B。该本地摘要用于检测意外损坏，不替代目标认证，也不能抵抗同时篡改内容和摘要。相同 B 字节按 digest 去重，不删除 A 或 B。目标的 `delivered` 历史位与观察分别保留，不能将观察称为 A 已投递。`operation` / `list_scope` 只暴露核过有界元数据的 `historical_unverified`，不读取完整 B；`read_supersession` 检查 A/B 的本地字节完整性并返回 `integrity_only`，调用方仍须重新认证观察含义。`pending` / `deliver` 只有在一致读快照内完成本地 A/B 及引用完整性检查后才不再重发；损坏时直接失败，不能静默隐藏。两者没有重做签名或来源认证，也不声称当前网络状态。

这是“在选定 view/UTC 向原目标观察到 B”的历史记录，网络读取与本地提交不能跨系统原子化；来源可能回滚、隐藏 B、变化或遇到重组。没有可转移的来源签名回执时，其他人不能仅凭本地数据库密码学证明目标曾服务该 B。已在途的 A 请求无法撤回；即使 A 后来确认投递，也分别保留 delivered 与 supersession。确认更新的 source 读回和后续本地 supersession 检查是按顺序发生的两次观察，不是跨库原子快照；检查之后的变化必须重新查询。实验接口不自动清理归档、观察或 signer 数据，旧 schema 数据库不会自动迁移。#49 (legacy issue #49) 仍跟踪实际网络认证、恢复和保留策略。

SQLite 使用 `synchronous=FULL`，仍依赖文件系统和硬件正确实现同步与锁。这里只能恢复成功写入当前数据库的状态，不保证任意断电场景、损坏或回滚备份可恢复。该模块未替代接收端 `SignedZoneStore` 的原子导入，不证明没有共同遗漏的更新或网络当前性。

## 本地测试

```sh
uv run --no-project --python 3.12 --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python -m unittest discover -s tests -p 'test_zone_outbox*.py' -v
```

故障及并发测试使用内存 signer；本地接线测试使用真实 `SnapshotSigner`、`SignedZoneStore`、`SignedOverlayBackend.run('import', ...)` 及签名验签，并用 base64 保留原始归档字节。该接线测试的链视图及 SMT 记录根核验为夹具，不代表真实节点、完整证明或网络联调已经完成。
