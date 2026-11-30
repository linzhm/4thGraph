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
