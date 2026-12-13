# Namespace 源码预览

[English](README.md) · [架构设计](architecture.zh-CN.md) · [交付清单](delivery.json)

Namespace 在 BSV 上提供名称租约，让读取方按 Lease 核验记录。**仅限隔离 regtest。** [版本索引](https://github.com/linzhm/4thGraph/blob/5155f462c3f1d44659e31eb894204d23801ae111/projects/namespace/versions/index.json)尚无当前发行版。本预览提供源码引用和使用说明，不含获准的二进制制品。请勿使用真实资金或生产密钥。

## 校验源码

清单列出的五份文件组成拟交付的阅读目录。另行取得带 Git 历史的[完整仓库](https://github.com/linzhm/4thGraph/tree/5155f462c3f1d44659e31eb894204d23801ae111)。在干净的检出目录中，先与独立认可的来源比对版本，再确认以下检查全部通过。

```sh
test "$(git rev-parse HEAD)" = 5155f462c3f1d44659e31eb894204d23801ae111 &&
test "$(git rev-parse HEAD:projects/namespace)" = f3c5ea4bed0ab8518cbc3eb9865b96936e0c55bf &&
git cat-file -e '5ab83547dbf0ff930943b916a921c0287ef5837a^{commit}' &&
python3 projects/namespace/verify_source.py
```

最后一项只覆盖导入文件及列明的适配。直付 Forth 快照另有摘要，无法追溯到原始提交。这些检查均不授权钱包操作。

## 使用源码

准备好 Python、Go 和固定版本的构建器后，在仓库根目录使用 `delivery.json` 列出的构建入口。例如，以下命令生成竞价包。

```sh
out=$(mktemp -d)
python3 projects/namespace/reference/build_direct_fixed.py --fourthgraph . "$out/auction"
```

每个包都要保留配套清单、模块和 Script 材料。使用前将清单摘要与独立批准值比对，核验引用的字节和策略。缺少批准或证据时停止。保留仓库许可。独立开发夹具留在源码树中，制品清单引用的 `cases.json` 等文件则须随包保留。请保留证明输入、承诺和独立选定的链视图供核验。未来版本分发前还需提供版本清单、制品摘要和可复现的校验说明。
