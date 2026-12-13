# 将固定 Groth16 验证器连接到 Script 构造词

[English](groth16-script-link.md)

提供 BLS12-381 连接配置后，`script-builder` Forth 可使用构建期词 `bsv-groth16-verify ( script -- script )`。连接的字节由已固定的 verifier Forth 和 VK 编译得到；该词不会在宿主中构造证明或执行验真。

```forth
bytes-param: tag 2 ;
: demo ( -- script )
    bsv-empty tag bsv-push op-drop
    bsv-groth16-verify op-verify op-1 ;
```

```sh
PYTHONPATH=src:. python3 -m fourthgraph.cli build demo.fth --kind script-builder \
  --entry demo --bind-bytes tag=abcd --link-groth16 link.json
PYTHONPATH=src:. python3 -m unittest -v tests.test_verifier_link
```

`link.json` 只包含 `source`、`source_sha256`、`libraries`（库名到 SHA-256）、`entry`、`verification_key`、`verification_key_sha256`、`public_inputs`、`script_era`、`witness_layout` 和 `arithmetic_plan`。源码及密钥路径相对于配置文件解析。编译器在发码前核对其摘要、导入库集合及公开输入数量和范围；`details.linked_groth16` 记录配置、源码、密钥和发码组件身份。重复 JSON 字段、缺失或长度错误的字节绑定、未使用或仅作为数据推入的组件会被拒绝。独立构造的配置与真实证明夹具见 `tests/test_verifier_link.py`。

`entry` 必须是非空字符串，指向验证器源码或其导入库中定义的 Forth 词，且该词的栈效应为 `( -- groth16-verified )`。

此检查确认组件出现在 Script 指令边界，不能证明所有可能分支都会执行它或其结果不会被忽略。应用须强制使用验真结果，并将声明绑定到自己的交易和策略；还须按对应 Script 时代独立验证完整花费。本选项目前仅支持显式 CLI 构建，build-request 和固定 plan 尚不包含连接配置；它也不生成 WASM 或见证构造器。

可用 `fp2_kernel_sha256` 固定随包提供的 Fp2 公式，值来自可信验证器构建清单。链接器使用同一份已核验字节编译，并始终报告其 SHA-256。未提供该字段的旧配置仍能构建，但不会强制使用某个 Fp2 摘要。

## 复用已批准的验证器包

`build --link-verifier-package link.json --package-output 新目录` 是范围明确的首个包连接路径：仅支持 BLS12-377 固定 VK、Chronicle `4thgraph.project-contract` 配置、一个或多个 `unsigned-fr-le32` 公开输入、固定锁及 `verify` 路径（历史 `4thgraph.project-contract/1` 归档包如 `versions/v0.6.0/project-abi-v1/five-input.zip` 不再接受）。Forth 入口使用 `bsv-empty bsv-groth16-verify`，必须**恰好**生成包中批准的完整锁；加前缀、后缀或其他包装均失败。现有 WASM 按内嵌的完整锁识别和准备，不能安全用于不同外层脚本。

连接配置恰含 `manifest`、`manifest_sha256`、`curve`、`vk_sha256`、`script_era`、`public_arity` 和 `public_codec`；`manifest` 相对配置文件解析，摘要需由调用方批准。编译器核对清单与引用文件摘要及长度、固定槽、路径、曲线、VK、时代、数量、编码、标量模数和证明包长度、描述承诺及完整 Script/主体身份。输出仍是普通构建 JSON，包含 Script 与连接身份，并把**原有**批准的 ASM、Script、manifest、WASM 原样复制到新目录；不调用 Go，也不声称新生成 WASM。模块按 `4thgraph.project-contract` 识别、构造锁、绑定候选并装配见证；证明由 Script 判定。

可执行中立夹具和负例见 `tests.test_verifier_package_link`。它会先构建当前 ABI 包、构建两次并逐文件比较，用历史两份 proof packet 经 `build_script_pubkey`、`recognize`、`prepare_spend`、`build_script_sig` 以及（在安装 `tx_engine` 时）固定 chain-gang 验证，另检查单输入打包以及身份／数量／时代／描述或候选不匹配拒绝。运行 `PYTHONPATH=src:. python3 -m unittest -v tests.test_verifier_package_link`；不意味着节点入块或新出证。

#196 历史 381 归档可用**同一** `4thgraph build` 命令及已有 `--link-groth16` 源码连接检查；可选 `tests.test_verifier_link_historical_archive` 需要 `HISTORICAL_SPV_ARCHIVE` 指向公开归档、本地 Git 对象 `77c46a1f7ef81f5c9a16ac51d784abea2a16dd66`。它重编译实际 256,635 B 验证锁并独立回放两笔完整归档花费。这是源码连接字节回归，**不是**新包连接路径：归档 VK 和见证布局的 381 项目合约包目前不可用。任意外层组合、其他曲线及生成应用 WASM 尚不支持；识别或装配 verifier 包不代表 Token 策略或交易绑定。

本地构建当前 ABI 五输入包并连接的示例命令见 [英文命令](groth16-script-link.md#reuse-an-approved-verifier-package)：使用 `projects/groth16-bls12-377/reference/build.py --dynamic-public --project-abi --public-plan compact-fused` 生成 `$DEMO/approved` 后再准备 Forth 和固定连接配置，分别输出到不存在的 `build-a`、`build-b` 并比较构建回执。示例使用开发测试夹具，并非生产密钥批准。构建回执同时绑定 Forth 源码摘要与复用的 manifest 摘要；复制的原 manifest 不会被改写为新源码身份。可选 SPV 命令为 `HISTORICAL_SPV_ARCHIVE=/path/to/closed-single-v014-cofactor-regtest PYTHONPATH=src:. python3 -m unittest -v tests.test_verifier_link_historical_archive`。
