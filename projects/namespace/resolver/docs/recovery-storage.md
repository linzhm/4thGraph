# 本地恢复存储的只读接口

`ZoneOutbox.list_scope(scope, cursor=None, limit=20)` 按 publication ID 升序读取单个固定 scope 的本地持久记录，包含 `queued`、`signing`、`canceling`、`abandoned`、`ready` 和各个目的地的 `delivered` 标志。结果为 `{items, next_cursor}`；游标是上一页最后一个已返回的 publication ID，结束时为 `None`。每页一个 SQLite 读取快照；跨页期间在游标之前插入的新记录不会自动出现，需要从头重扫。分页不是实时事件流。

每页最多 50 项，默认 20 项；另有 4 MiB 累积读取预算，包含持久 intent、archive 和保守元数据开销。预算不足时提前截页，游标仍指向最后一条已返回记录。单条超出预算时，列表返回仅含 scope、ID、长度和 `metadata_only: true` 的摘要：内容未读取、未验证，不能据此授权操作。调用方可使用 ID 通过 `operation(scope, id)` 显式读取和验证单条记录，之后继续分页；单项读取允许使用更大的内存。`read_archive(scope, id)` 返回经本地摘要和规范编码核对的原始字节，未准备时返回 `None`。不存在的 ID 抛 `KeyError`。两个单项读取都不是认证远端来源的操作。

这些读取不替代对当前链视图、签名、时间及来源的重新核验。`delivered` 仅表示本地曾经验证过该目的地的交付回执，不代表来源现在仍在线、仍持有该归档或仍是最新记录。不能依据历史标志覆盖当前状态。记录完整性有误、旧库缺少恢复所需字段、数据库不存在时返回错误，不创建或迁移数据库。

`SnapshotSigner.lookup_fence(policy_value, context, owner_hash160, authorization, publication_id=..., agent_key=...)` 先使用与签名及 fence 相同的身份和授权校验，然后在单个只读视图中读取已有 fence。存在时返回精确的 `{scope, publication_id, signed_sequence}`；合法请求的记录不存在时返回 `None`。`signed_sequence` 为 `None` 表示屏障建立前没有已提交签名，整数表示屏障记录了该序号；它既不撤回已产生的签名，也不证明网络交付。若 fence 与本地签名记录不一致则报错。不存在的数据库或旧库缺少 fence 表时抛错，不创建、修复或迁移。

验证：

```sh
uv run --no-project --python 3.12 --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python -m unittest discover -s tests -p test_recovery_public_storage.py -v
```
