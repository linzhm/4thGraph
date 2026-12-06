# STAS 3.0 冻结与解冻对照

使用 STAS 3.0 的 `FREEZABLE` 标志和独立的 20 字节 `freezeAuth`。冻结与解冻均保留原持有人和 10,000 染色聪。普通 P2PKH 赞助输入提供 30,000 聪并收取 BSV 找零。夹具使用公开测试密钥和合成前序交易，结果范围为离线完整输入 Script 复验。 [规范 v0.2.4](https://stastech.org/docs/spec)

固定 Rust SDK 的 `build_stas3_locking_script_with_engine` 为初始输出写入真实权限字段。两个管理工厂保留该字段。固定版本的冻结工厂在解锁槽 3 将序列化的 `OP_2` 字节写成 `0152` 数据推入。空 `var2` 的冻结夹具将该槽改为 `52`（`OP_2`），保留签名和完整有序输出。解冻直接使用 SDK 产物，并花费实际冻结交易的 `vout 0`。 [固定 Rust SDK](https://github.com/Bittoku/bsv-sdk-rust/tree/825a8240063724deb2d2255bb979a5a553db490f) · [固定脚本模板](https://github.com/stassso/STAS-3-script-templates/tree/38b334f988c600865a0b45804fc7cc18a54f6dd9)

| 场景 | 结算原文 | 代币解锁脚本 | 手续费 | 完整输入复验 |
| --- | ---: | ---: | ---: | --- |
| 冻结 | 6,535 B | 3,325 B | 1,656 sat | 通过 |
| 解冻 | 6,536 B | 3,325 B | 1,656 sat | 通过 |

代币锁为 2,965 字节。固定 SDK 按估算大小和 500 sat/kB 计算普通手续费。原始 SDK 冻结见证和用持有人替代授权人签名的控制均在代币输入失败，普通赞助输入均通过。 [原始交易与三套复验结果](evidence/stas-management.json.xz)

从仓库根目录按现有 STAS 对照使用 Rust 1.95.0，并安装固定 chain-gang。下列命令复用 SDK 和模板安装入口，并用 BSV Node 1.2.3 调用 `verifyscript`。也可直接运行实验脚本，只执行 SDK 与 chain-gang 复验。

```sh
python -m pip install -r tools/requirements-chronicle.txt
bash tools/verify_node.sh -- bash projects/coloroot/experiments/stas-management/run.sh \
  projects/coloroot/workspace/stas-management
```

输出目录中的 `stas-management.json` 包含交易字节、实际出点、开销和各引擎结果。固定夹具原文的 SHA-256 为 `a19c2fc0bd0c0f29d3128fcc63b7d7ef615823a2a01778653c242096aa4a4d94`，计时随运行变化。
