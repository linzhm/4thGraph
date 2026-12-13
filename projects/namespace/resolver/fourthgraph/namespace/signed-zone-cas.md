# Signed Zone 本地条件导入

`SignedZoneStore.publish(raw, verify, baseline=reference)` 允许调用方对**已经存在**的选定 Zone 视图执行条件写入。`baseline` 必须为完整的 `ArchiveRef`；scope、domain、target 和 height 必须与独立验证的新归档一致。归档验证仍在调用方批准的链视图、策略、签名和时间下完成，不能把提供方的引用当作验证结果。

在同一 SQLite `BEGIN IMMEDIATE` 事务内，存储检查完整当前引用（含 sequence、snapshot digest、object digest、size），只有等于 baseline 才能写入新归档和 head。发生变化或被隔离时返回 `cas_mismatch`，不会写入对象、head 或回执。该比较与同一数据库的所有写入串行化，跨进程有效；不同数据库、复制落后的副本和绕过 SQLite 的文件修改不在此保证中。

成功时在同一事务持久记录完整 baseline 到完整结果引用。相同请求重启后重试，只有当前 head 是精确的新引用、实际存储字节与请求逐字节相同、且存在原 baseline 到结果的回执时返回 `duplicate`。若 baseline 已是同一完整结果且字节一致，也返回 `duplicate`。同一签名语义但不同归档字节不算精确重试；当 baseline 仍为当前 head 时返回 `different_archive`。较旧序号不会覆盖较新 head；同一序号的不同签名快照仍触发现有冲突隔离。严格的 scope 序号水位、head 比较和持久回执共同阻止普通接口通过旧 baseline 发生 ABA。回执目前随数据库保留，尚无回收机制。

本地 `SignedOverlayBackend.run('import', ...)` 接受可选 `baseline` 对象，格式与 `reference` 相同；它不是公开远程写入协议。若不提供 baseline，原有镜像导入的水位、同语义重包装和冲突处理不变。缺失 head 不代表空基线，本接口不提供条件创建。

测试（包括两个真实 Python 进程并发争用、重启精确重试、过期基线、冲突、字节损坏、事务失败回滚和本地 Overlay 适配）：

```sh
uv run --no-project --python 3.12 --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python -m unittest discover -s tests -p 'test_bsv_signed*cas.py' -v
```

为验证真实签名与 Overlay 对接，在[统一解析本地环境](../../docs/overlay-resolution-reference.md#复跑)准备所有依赖和批准变量后，还可运行：

```sh
uv run --no-project --python 3.12 \
  --with-requirements "$YNS_4THGRAPH_CHECKOUT/tools/requirements-chronicle.txt" \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python -m unittest discover -s tests -p test_bsv_signed_overlay_cas_regtest.py -v
```

该测试使用隔离 regtest 生成根和 Lease，向运行的本地 Overlay 导入经真实签名校验的 Zone，执行 CAS 并通过 BRC-24 读取结果。夹具选定的链视图不代表实时生产选链或远程运营商部署。
