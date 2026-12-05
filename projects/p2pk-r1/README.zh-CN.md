<!-- Generated from manifest.yaml with Copier. -->

# P2PK-R1 v0.1.0

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

P2PK-R1 让 P-256 设备密钥直接在 BSV 上授权花费。入金时提供完整公钥，编译器提前计算该公钥和生成元的点表，见证携带本次签名和交易授权。

[协议](docs/spec.zh-CN.md) · [算法与执行](#算法与执行) · [复现方法](#复现方法) · [完整交易与栈测量](#完整交易与栈测量) · [实测数据](versions/v0.1.0/measurements.json)

| 入口 | 用途 |
| --- | --- |
| `compile_lock` | 校验 P-256 公钥，生成对应的锁与 OTDA 重建程序。 |
| `unlock` | 让外部签名器签署当前输入摘要并构造见证。 |

## 算法与执行

固定公钥窗口对照组复用 P2PKH-R1 的 P-256 算术、PUSHTX 绑定和 v0.8.0 窗口，把公钥校验移到编译时。

编译器对照了无符号和有符号联合 comb。版本夹具选中的构造每个标量用三齿，共 86 行和 85 次倍点，表中保留 32 个代表点。编译器从同一构造生成锁和逐字节匹配的重建程序。 [Forth 入口](forth/p2pk-r1.fth) · [协议](docs/spec.zh-CN.md)

## 复现方法

在仓库根目录运行，使用 [P2PKH-R1 编译与复放依赖](../p2pkh-r1/forth/README.md)。

```sh
PYTHONPATH=src:.:projects/p2pkh-r1/reference:projects/p2pkh-r1/forth:projects/p2pk-r1/forth python projects/p2pk-r1/forth/compile_p2pk_r1.py --candidate signed-comb-3 --public-key 048e533b6fa0bf7b4625bb30667c01fb607ef9f8b8a80fef5b300628703187b2a373eb1dbde03318366d069f83a6f5900053c73633cb041b21c55e1a86c1f400b4
PYTHONPATH=src:.:projects/p2pkh-r1/reference:projects/p2pkh-r1/forth:projects/p2pk-r1/forth bash tools/verify_node.sh --profile raised -- python projects/p2pk-r1/reference/compare.py --check-release
```

构建命令用一个公开测试公钥生成两份脚本，输出 JSON。验证命令重建归档字节，并在 BSV Node 和 chain-gang 上核对花费尺寸，覆盖错误所有者签名、错误逆元、多余公钥和改动锁定时间。

## 完整交易与栈测量

### 实测结果

| 构造 | 夹具首个公钥的锁 | 两进两出 BIP143 ALL | OTDA ALL | 配对 OTDA SINGLE |
| --- | ---: | ---: | ---: | ---: |
| P2PKH-R1 v0.8.0 | 41,114 B | 82,998 B | 93,612 B | 93,541 B |
| P2PK-R1 原窗口对照组 | 40,614 B | 81,866 B | 101,034 B | 91,401 B |
| **P2PK-R1 v0.1.0 有符号 comb** | **29,209 B** | **59,071 B** | **77,673 B** | **68,323 B** |

锁字节数随公钥略有变化。夹具里有符号 comb 的两个收款锁分别为 29,212 B 和 29,221 B。原窗口对照组的 OTDA ALL 付款变大，因为两个不同公钥的输出各用一份重建程序。

对同为一进一出、输出为单字节 `OP_TRUE` 的交易，4thGraph 实测花费为 **323 B**。Brendan Lee 的 BSV 测试网样本锁为 **29,584 B**、花费为 **231 B**。本夹具的锁短 **375 B**，见证多 90 B，另有 2 B 的长度前缀差。 [版本实测](versions/v0.1.0/measurements.json) · [Lee 的入金](https://test.whatsonchain.com/tx/51c53430fe63108a2a1ddd231253df069fb424cc6f1bb0ee60b4b07792d3579a) · [Lee 的花费](https://test.whatsonchain.com/tx/476611a431172df767a73349522536fa78d63a83b560efbb695b853bf60b4b80)
