<!-- Generated from manifest.yaml with Copier. -->

# RISC Zero 简洁收据

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md)

## 开发入口

对尚未发布的 BSV Script transcript 切片比较等价的 Poseidon2 下沉方案。完整收据由 SDK 另行验证。

[算法与执行](#算法与执行) · [复现方法](#复现方法)

| 入口 | 用途 |
| --- | --- |
| `check-shared-m4-accum-samples` | 使用组合优化复放固定的递归控制与累加器 transcript。 |
| `check-rotated-m4-accum-samples` | 在 Poseidon2 局部轮保持通道顺序，复放同一 transcript。 |
| `check-compact-accum-samples` | 用有界的分组归约及外部线性层栈复用复放累加器 transcript。 |

## 算法与执行

复用 M4 公共和并逐项消耗旧栈项，保持 BabyBear 取模不变。

## 复现方法

按[离线实验指南](experiments/shared-m4/README.md)对照已实测方案并复跑共用夹具。
