# Charter 集成

[English](README.md) · [协议与历史证据](projects/charter/README.md)

从根目录进入 `apps/charter` 后可沿用历史项目命令。应用来源为
[charter/dev 固定提交](https://github.com/linzhm/4thGraph/tree/7c5a07f1fd88e94d98b27e783152ace9198f42f6/projects/spv-token)。
相邻目录保留独立 CLI 打包需要的 Python 模块、Script 引擎依赖说明和 SHA-256 电路引用文件。
这些兼容模块只供应用内部使用。历史命令涉及的外部仓库、平台工具和可选后端仍需另行准备。

按[离线复验命令](README.md#offline-checks)在独立子 shell 内运行，避免影响平台导入路径。
Desktop 无签名夹具只依赖 Python 标准库。签名依赖保持独立。
调用 `LifecycleProver.prove` 时须传入 `statement=policy.statement(openings, action)`。
接口测试在准备见证时停止。新旧构建摘要及不变的参考输出摘要见英文页。

本次覆盖本地集成。实际钱包、公开网络结算、新证明和当前平台 SDK 原生接入仍需分别验收。

## Charter CLI 目录迁移

包内目录改为 `projects/charter/`，命令仍为 `spv-token`。ZIP 条目路径改变了 Python 3.12 构建摘要。

- 迁移前（cb7d2e75）SHA-256 `6d4fb1911d81832022bd8e32bb6d17cfd88e59b5ad9ca53b66f629c81d449515`
- 迁移后 SHA-256 `2c259505c9bb5b381a51e78662a792f3f573ceb79801d81bc81c767593666857`
