# 构建与复验 BW6-761 Groth16 v0.1.0

[English](verification.en.md) · [协议规范](spec.zh-CN.md) · [项目](../README.zh-CN.md)

## 构建与验证

使用 Python 3.11 或更新版本、Go 1.25.14、支持 WASI Preview 1 的 Node.js，以及固定在提交 `74676b9c002c452e7f21a9ed9265f4972bef03f6` 的 chain-gang。Go 版本用于重现已发布的 WASM 字节。复验脚本通过 pip 安装记录核对 chain-gang 的提交。在该 Python 环境中从仓库根目录执行。

```sh
PROJECT=projects/groth16-bw6-761
RELEASE="$PROJECT/versions/v0.1.0"
PYTHONPATH=src:. python3 "$PROJECT/reference/build.py" "$RELEASE/fixtures/public-9.json" "$PROJECT/workspace/rebuild"
diff -qr "$RELEASE/contract" "$PROJECT/workspace/rebuild"
PYTHONPATH=src:. python3 "$PROJECT/reference/replay.py" "$RELEASE/contract"
```

构建需要尚未使用的输出目录。仓库中的包包含锁定脚本、描述符和 WASM 二进制。构建报告列出 4thGraph 的公式调度和候选字节数。使用 `--baseline --script-only` 可生成未优化的锁。[构建报告](../versions/v0.1.0/build.json)

在具有 Rust 的 Python 环境中，可执行 `python3 -m pip install 'git+https://github.com/linzhm/chain-gang.git@74676b9c002c452e7f21a9ed9265f4972bef03f6'` 安装固定版本。执行以下命令可在同一环境中启动隔离的 BSV Node regtest，对明确指定的上一输出调用 `verifyscript`。

```sh
bash tools/verify_node.sh --profile long-script -- python3 "$PROJECT/reference/replay.py" "$RELEASE/contract" --with-bsv-node
```

复验使用完整序列化的上游和花费交易，交易版本为 2，Chronicle 激活高度为 2，上一输出高度为 3，花费高度为 4。夹具构造一笔包含证明授权输出的上游交易。针对已发布模板的两个正例使用 WASM 返回的锁和解锁脚本。复验同时覆盖错误声明、错误证明、错误密钥、离曲线点、小阶点、越界编码和错误模板。[复验与度量](../versions/v0.1.0/measurements.json)

原生 gnark 夹具生成程序使用关系 `Root² = Result`，公开结果为 9 或 16。临时设置只在生成进程中使用，输出仅包含公开证明和验证密钥。BLS12-381 对照在相同电路和固定声明上复用已有的 Chronicle projective-cofactor 后端，并使用独立夹具。以 `go -C "$PROJECT/reference/fixture" run . "$PWD/$PROJECT/workspace/fresh"` 可在工作区生成一套新夹具。每次生成的证明和密钥不同。[夹具源码](../reference/fixture/main.go) · [BLS12-381 对照夹具](../versions/v0.1.0/fixtures/bls12-381-comparison.json)
