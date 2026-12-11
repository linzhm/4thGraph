<!-- Generated from manifest.yaml with Copier. -->

# Poker

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md)

## 开发入口

Poker 是一个尚未发布的多人 mental poker 客户端，以预锁担保支持纯 BSV 合约结算。

[协议](docs/spec.zh-CN.md) · [算法与执行](#算法与执行) · [复现方法](#复现方法)

| 入口 | 用途 |
| --- | --- |
| `forth/default-deduction.fth` | 根据活跃玩家人数、未决游戏资金和违约者尚未下注的余额，计算违约担保扣款。 |
| `forth/poker-v1.fth` | 构建六席资金动作、逐街放行和结算所用的 v1 WASM 包。 |

## 算法与执行

首个可玩范围为六人桌无上限德州扑克现金局，覆盖大厅、入座买入、私密对局、可核验结算、手牌记录和离桌兑现。[产品需求](docs/product.zh-CN.md) · [德州扑克术语](CONTEXT.md)

4thGraph 实现和回放花费约束及证明验证。[合约范围与参考基线](docs/spec.zh-CN.md)

## 复现方法

[复现 Poker v1 宿主](docs/poker-v1.zh-CN.md)，覆盖归档的普通过牌和全下分支。

[从 Git 复现参考基线](docs/baseline.md)，包含 E01/E02、原始节点实验和校验和。

安装仓库的[文档依赖](../template/README.zh-CN.md)后，从仓库根目录运行。

```sh
python3 tools/project_readme.py poker --check
PYTHONPATH=src:. python3 projects/poker/reference/check_default_deduction.py
```

第二条命令编译扣款片段，并在宿主 Script 模拟器中检查 E01、E02 等用例。固定 E02 的带资金验证见 [chain-gang 离线回放](reference/e02-forth-chain-gang/README.md)和[归档节点证据](versions/e02-forth-regtest/README.md)。
