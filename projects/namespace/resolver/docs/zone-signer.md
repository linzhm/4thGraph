# 持久化签名 Zone 的发布序号

持有人授权中的命名空间、Zone、控制出点、规则、策略和持有人公钥确定一个签名流。发布者用独立批准的链视图核对这些字段及持有人签名。相同授权正文换一份签名仍属于原流。转让或更新产生新控制出点时，新的持有人授权开启自己的序号。

## 本地发布

准备好参考环境中的链配置、目标块、`YNSOFFLINE` 证明、持有人授权及已授权的发布者私钥。在第一次发布前明确创建一个持久数据库。应用或主备发布进程重启时继续使用同一数据库。

发布/导入/出证明令的维护水位必须使用独立于在线解析器的数据库：这些维护工具不参与在线 policy 的视图和锁协调，不能直接写入在线防回退库。历史记录核验使用[独立的无副作用接口](historical-evidence.md)。

```sh
python3 python/yns_offchain_signer.py --init "$YNS_SIGNER_DB"

python3 fourthgraph/namespace/bsv_offchain_resolution.py \
  --config "$YNS_CHAIN_CONFIG" --apex pay.mo --policy-bundle "$YNS_POLICY_ROUTE" \
  --target "$YNS_TARGET" --height "$YNS_HEIGHT" --fixed-slot-regtest publish \
  --agent-key "$YNS_AGENT_KEY" --authorization "$YNS_AUTHORIZATION" --records "$YNS_RECORDS" \
  --signer-db "$YNS_SIGNER_DB" --publication-id "$YNS_PUBLICATION_ID" \
  --watermarks "$YNS_WATERMARK_DB" --output "$YNS_ARCHIVE" \
  --not-before "$YNS_NOT_BEFORE" --not-after "$YNS_NOT_AFTER" --ttl "$YNS_TTL" \
  --utc-lower "$YNS_UTC_LOWER" --utc-upper "$YNS_UTC_UPPER"
```

`YNS_PUBLICATION_ID` 由调用方在每次新的发布操作前产生并保存，为 16 字节小写十六进制字符串，例如可用 `python3 -c 'import secrets; print(secrets.token_hex(16))'` 生成。一次操作的重试必须使用相同 ID 和相同内容、授权范围及有效窗口；同一范围内复用 ID 提交不同意图会失败。新的操作必须使用新 ID，即使内容回退到更早的 Zone 根，也会取得新的序号。相同 ID 用于不同授权范围时互不干扰。

初次有效准备在该授权流内取得序号 1；每个新的发布操作取得下一序号。发布者在同一个 SQLite 事务中提交序号和完整签名，再把快照交给发布流程。数据库写入失败会回滚。若写入已提交但归档导出或发送失败，使用相同 ID、授权、记录和时间参数重试可取回相同的签名，无需分配新序号。较新版本已获接纳时，发布入口的水位检查仍会拦住较旧版本。签名器不保存完整 Zone、授权和待发布任务；调用方必须保存重试所需材料。完整归档的崩溃恢复尚需单独实现，不能仅凭签名器数据库声称发布包已持久化。

发布者实例和接收端水位各有职责。主备可共享同一台机器上支持 SQLite 锁的持久状态。失去最新已提交状态后，旧备份和各自初始化的数据库无法保证序号单调。此时从已知最新状态恢复，或通过新的链上控制出点和授权开启新流。初始化拒绝覆盖已有文件。发布命令在数据库缺失时失败。历史回放可照旧显式传 `--sequence`，与 `--signer-db` 互斥。

## 可选的条件签发

`SnapshotSigner.prepare(..., baseline=...)` 可以在分配新序号前要求 signer 的同一授权流仍停留在调用方批准的已签基线。非空基线形状为 `{"scope": "…", "sequence": 1, "snapshot_digest": "…"}`；摘要必须是协议 `verify_signed_zone` 返回的 `snapshot_digest`，不是归档文件或完整签名交易的哈希。显式空流为 `{"scope": "…", "sequence": 0, "snapshot_digest": null}`。scope 由调用方独立认证的授权确定，必须一致；调用方不能省略 scope、提供数字之外的序号或用其他格式代表空流。

对新的 publication ID，signer 在同一 SQLite `BEGIN IMMEDIATE` 事务中读取并验证本流最新签名，检查序号与摘要后才分配后继；不匹配会拒绝且不消费序号。若前一条签名已过 UTC 有效期，signer 仍在其原生有效时间点验证它作为历史基线；这不表示它现在仍可解析。待签快照仍必须通过调用者提供的当前 UTC 检查。

对已签 publication ID，重试只在现有意图一致时返回同一签名，即使本流后来已有更高序号；重试仍受 fence 和当前 UTC 限制。条件值本身不会随已签操作保存，因而使用 outbox 的调用方必须将原始基线和完整操作意图一起持久化。fence 先于重试或分配生效；它不会撤销此前已签的快照。

不传 `baseline` 或显式传 `None` 沿用无条件签发，**不会**自动读取本地状态替调用方构造条件。如果希望条件更新具有预期约束，所有该 scope 的写入者都应采用同一受控 signer 和条件策略；无条件调用、回滚备份或独立 signer 数据库不受此约束。该检查只约束 signer 已签历史，不证明 source、镜像或所选链视图当前，目标导入仍需独立的原子条件检查。现有含 publication ID 和 fence 表的数据库无需更改；更早 schema 不会自动迁移或凭空补状态。

此前以内容作为去重键的实验数据库没有 publication ID 字段，不能用于当前签名器；本未部署版本不提供自动迁移。重建实验状态时必须遵循上面的授权范围和最新状态要求，不能用空库冒充同一范围的连续序号。每次重试仍重新验证调用方提供的 UTC 区间，已过期或时间不确定的快照不会因为同一 ID 而被返回。

## 放弃待处理发布

本地 `SnapshotSigner.fence(policy_value, context, owner_hash160, authorization, publication_id=..., agent_key=...)` 为指定授权流和发布 ID 写入持久屏障。调用方须先独立认证控制上下文，且仅向获授权的本地进程开放该操作。方法检查持有人委派签名和匹配的 agent 私钥；公开的委派证书本身不能证明调用者身份，也没有提供网络访问认证。调用方需要自行建立其权限边界。

签名准备和屏障写入使用同一 SQLite 数据库的串行事务。若屏障先提交，该 ID 的后续签名请求会被拒绝；若签名先提交，屏障保留签名行及其序号，并在结果的 `signed_sequence` 中返回该序号，否则返回 `null`。结果还包含实际 `scope` 和 `publication_id`。同一屏障重试从持久数据返回相同结果，因此调用方可在进程重启或本地响应丢失后重试。放弃操作不检查快照 UTC：即使待放弃快照已过期，也可以设置屏障。

屏障不能撤回先前签名或已经发出的记录，也不能替代当前性检查。所有同一授权流的签名和屏障必须使用同一线性一致的 signer 状态；独立数据库、旧备份和绕过该 signer 的签名无法保证顺序。文件及目录权限、SQLite 锁和持久化能力由运行环境提供。外部 signer 或网络连接尚未实现；外部服务需要认证请求与回执，并提供同等持久的串行屏障语义，不能仅凭超时或回执字符串声称屏障已生效。

本次数据库新增屏障表；没有该表的旧实验库不会自动升级，应拒绝使用，不能删除并重建一个空库来冒充同一授权流的连续状态。outbox 端的取消状态转换、恢复及与该屏障的联调由后续工作完成。
