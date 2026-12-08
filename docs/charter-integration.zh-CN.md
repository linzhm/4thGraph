# Charter 独立命令行接入预览

[English](charter-integration.md)

4thGraph 可从固定源码重建 Charter 独立命令行，不恢复旧版根目录 SDK。Charter 源码与 Two-Slot 交易夹具仍在 [Charter 集成分支的固定提交](https://github.com/linzhm/4thGraph/tree/7c5a07f1fd88e94d98b27e783152ace9198f42f6/projects/spv-token)。此入口不安装 Foundry 原生适配器，也不改变协议规则。

## 离线重建

需要 Git 与 Python 3.12 或更新版，并提前备好含提交 `7c5a07f1fd88e94d98b27e783152ace9198f42f6` 的本地仓库。在当前 4thGraph 工作目录执行：

```sh
python3 tools/build_charter.py --source-repo /path/to/charter-checkout --output ./charter-cli
./charter-cli --help
```

构建只读已提交的源码，不改动两个工作树。可执行文件须匹配 SHA-256 `25424533d3e2b3e5cfdb868636f7e2e36579cfdcfc2bb161cd58b309eff82a40` 才会写出，不覆盖已有文件。字节一致只证明复现了评审包，不等于新出证或网络结算。

离线区块包含可用 [固定 Testnet 探针](https://github.com/linzhm/4thGraph/blob/7c5a07f1fd88e94d98b27e783152ace9198f42f6/projects/spv-token/README.md#verify-the-chronicle-testnet-coinbase-offline) 核验。生命周期演示另需 Charter 固定版本的 Script 引擎。Forth 源码评审 [#359](https://github.com/linzhm/4thGraph/pull/359)、Foundry 原生接入及使用测试资金的公开 Testnet 验收各自独立。
