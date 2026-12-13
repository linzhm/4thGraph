# 固定视图下的历史记录核验

`fourthgraph/namespace/bsv_self_verifying_lookup.py` 可离线核验固定槽位证据和直付委派证据。调用方独立指定根、规则、WASM、已经接受的区块视图及要检查的 UTC 区间；证据包不能替调用方选择这些条件。该工具返回 `verification_scope: historical`。

核验从指定视图验证名称控制与委派，再验证授权、快照签名和记录路径。`snapshot_existence_at_time: not_proven` 表示：即便签名声明的有效期覆盖所选 UTC，也不能仅凭它证明快照在该区块或当时已经存在；持有人可能在后来对相同声明签名。结果不证明当前链尖、当前未花费或不存在未披露的新快照，也不能直接作为在线解析结果。

历史验证不接收、读取或更新在线解析器的持久序号水位，也不输出当前可用的缓存 TTL。在线查询应走宿主批准视图及时间策略，独立处理当前性、序号防回退和缓存。

`bsv_offchain_resolution.verify_historical_record` 和该模块的 `verify-historical` 命令也使用历史语义；签名记录结果标注历史范围及无法证明快照当时存在，不提供可用于缓存的 TTL。发布、导入和生成证明属于维护操作，必须使用与在线解析独立的水位库。

## 从 Overlay 取得签名子域证据

直付证据文件保存公开路由和签名记录包。采集时按同一个本地批准视图请求路由和记录，核对 BRC-24 指向的实际租约出点并独立验签，再新建文件。文件可交给任意离线验证者。源站或镜像的地址、TLS 信任根、链视图、验证器配置和水位数据库留在证据文件之外。

用于采集和核验的直付批准文件包含 `profile`、`chain`、`rules`、`root_outpoint`、`view`、`fourthgraph`、`manifest` 和 `manifest_sha256`。链视图须由调用方独立接受。`--sources` 使用[运营方来源配置](overlay-three-operator-acceptance.md#inputs-to-agree-before-the-run)。仅在使用紧凑父域路由时启用 `--compact-provenance`，并设置[本地批准的 V8 验证器](direct-fixed-zone-replay.md#resolve-the-signed-child-with-a-compact-parent)。

```sh
yns_direct_python fourthgraph/namespace/bsv_self_verifying_lookup.py \
  --local-approval "$YNS_APPROVED_VIEW" --evidence "$YNS_CAPTURED_EVIDENCE" \
  --collect-from "$YNS_OVERLAY_ORIGIN" --sources "$YNS_SOURCES" \
  --apex pay.mo --name api.pay.mo --kind A --utc-lower 1004 --utc-upper 1004 \
  --compact-provenance
```

## 停服后独立核验

核验时只读取本地批准文件和导出的证据。签名快照中可证明的记录缺失返回 `record_absent`；策略要求签名记录时，缺少记录包或权属证明与批准视图不符返回 `evidence_unavailable`。同一证据文件可在独立进程中核验，先前的在线缓存和水位不会参与。

调用方应检查 JSON 的 `status`。格式或输入错误以退出码 2 报告，证据不足也可能作为正常 JSON 结果返回。

```sh
yns_direct_python fourthgraph/namespace/bsv_self_verifying_lookup.py \
  --local-approval "$YNS_APPROVED_VIEW" --evidence "$YNS_CAPTURED_EVIDENCE" \
  --apex pay.mo --name api.pay.mo --kind A --utc-lower 1004 --utc-upper 1004 \
  --compact-provenance
```

固定槽位证据仍可用同一个核验命令，并省略 `--compact-provenance`。示例的 UTC 属于 regtest 夹具。对应的直付回归从两个本地 Overlay 独立采集，停止两个进程后再离线核验。普通委派和公开子域准入的剩余边界由 #28 (legacy issue #28) 跟踪。

使用[紧凑父域签名测试的环境变量](direct-fixed-zone-replay.md#resolve-the-signed-child-with-a-compact-parent)即可复跑同一验收。

```sh
YNS_TEST_DIRECT_HISTORICAL_EVIDENCE=1 yns_direct_python \
  -m unittest discover -s tests -p 'test_bsv_direct_historical_evidence_regtest.py' -v
```

设置 `YNS_DIRECT_HISTORICAL_EVIDENCE_REPORT` 可在指定新文件保存实测回执。
