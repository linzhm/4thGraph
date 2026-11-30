# Contributing to 4thGraph

**English** · [简体中文](#简体中文)

## Make the review boundary the PR boundary

One PR should answer one merge decision: **what contract, behavior, or documented capability changes, and how can a reviewer verify it?** Keep the tests, fixtures and documentation that prove that change in the same PR. Split changes that can be accepted, reverted, or released independently. Do not split a single invariant across PRs if that would leave a broken or unverifiable intermediate state.

- Put reusable compiler, Forth language, CPN, ABI, test harness and measurement changes on the **4thGraph platform** line. Demonstrate shared behavior with a neutral fixture where practical.
- Put a curve's implementation, encoding, verifier-specific optimization and release evidence on that **verifier project's** line. Put shared improvements in a separate platform or library PR only when there is a clear reusable contract.
- Put issuance, transfer, burn and provenance policy on the **SPV Token application** line. If the application exposes a missing platform or verifier capability, extract it and link the application PR to that dependency. An application replay is not a reason to put application policy into a shared interface.

## Branches and bases

| Change | Typical branch | Base |
| --- | --- | --- |
| Compiler, language, ABI, CPN, measurement or test tooling | `feat/compiler-<topic>`, `feat/cpn-<topic>`, `feat/abi-<topic>` or `fix/<topic>` | `main` when independently ready; otherwise `dev` for active integration |
| A specific verifier project | Existing project branch, or `feat/<curve>-<topic>` | `main` when independently ready; otherwise `dev` for integration with other work |
| SPV Token policy, integration or replay | `feat/spv-token-<topic>` | `spv-token/develop`; only a separate platform change may target `main` |
| Documentation with no implementation dependency | `docs/<topic>` | `main` |

Treat these names as routing conventions, not a reason to rename existing branches. Use a separate branch and worktree for each independent change when other work is in progress. Use a stack only for a real dependency: set the child PR's base to the parent branch and state the order (for example, **ABI → verifier adapter → Token integration**). After the parent merges, retarget the child, compare its diff with the reviewed increment, and rerun checks on the new base. Do not merge a stack simply because GitHub reports no conflicts.

### Integration lines and task slots

Keep `main` for accepted work and releases. Use `dev` as the shared development integration line for active platform and verifier changes that need joint acceptance. Promote only reviewed, bounded changes with reproducible integration evidence; do not promote the entire branch by default. Keep SPV Token exploration and development on `spv-token/develop` until application acceptance is explicitly recorded. Research and abandoned experiments do not enter `dev`.

Each temporary work slot has one issue, direction, owner, base and observable exit. Compiler/DSL slots focus on language and lowering; CPN and tooling slots focus on executable layout comparisons; verifier slots are separated by curve or common interface; Token slots focus on application behavior. Open no empty persistent branch for a label.

Close each slot explicitly: merge and verify the destination, or close the PR as superseded or abandoned. Retain an immutable archival reference only for unique evidence with a named consumer. Verify the merged or archival reference is recoverable before removing the remote task branch; never remove work from a user's dirty worktree or rewrite integration history.

## Issue, branch, and PR linkage

- Title: **Direction / component: observable outcome**. `Compiler / DSL`, `Compiler / CPN`, and `Compiler / ABI` are components of one Compiler/Toolchain direction. Other directions include `Verifier / <curve-or-interface>` and `SPV Token / <area>`. The body records the intended merge line, acceptance evidence, and actual dependencies.
- Start a task branch when work starts. Use `feat/<area>-<issue>-<short-outcome>` (or `fix/…`, `docs/…`), e.g. `feat/cpn-198-layout-comparison`. One PR has one primary issue and one target. Use `Refs #198` for partial/integration work, `Depends on #N` for real prerequisites, and `Replaces #N` for supersession. Reserve `Fixes #N` for full acceptance on the final destination. Milestones track acceptance batches, not the status of branches.

## PR lifecycle

| State | When and what next |
| --- | --- |
| Draft | Implementation, a required dependency or evidence is incomplete. Mark Ready when scope, base, dependencies and results are reviewable. |
| Ready for review | Open and non-draft; not yet cleared to merge. Small fixes can stay Ready. Return to Draft when scope/base changes materially or required evidence becomes invalid. |
| Merged | The exact head and destination passed required review and checks, and the destination was read back. Close the issue only at full acceptance; retire the temporary branch after checking dependencies. |
| Closed without merge | Superseded or abandoned. Record why, point to its replacement or retained evidence where applicable, then retire the branch. |

Draft and Ready are both Open on GitHub. Write blockers in the PR description rather than creating another PR state.

## What every PR records

1. **Scope:** the affected layer, linked issue, intended behavior, and what is out of scope.
2. **Base and dependencies:** target branch, prerequisite PRs, and the order they must land. Mark exploratory candidates as Draft.
3. **Evidence:** exact commit, reproduction commands, cases run and skipped, and observed results. Distinguish host-only tests, offline Script replay, node replay, and mined regtest. For optimizations, match inputs and guarantees before comparing cost.
4. **Replacement and compatibility:** state whether a released lock, ABI, or fixture changes. If the PR replaces another, say what moved and what did not. Close the old PR only after its required contents have a verified home. Preserve its history.

Prefer a short PR with a clear result to a large batch or an arbitrary line-count rule. Use the [documentation maintenance guide](docs/maintaining-docs.md) and [PR template](.github/pull_request_template.md). When providing English and Chinese, place English first.

---

## 简体中文

### 按评审边界拆 PR

一张 PR 只回答一个合并问题：**改了哪条合同、哪个行为或哪项能力，评审者怎么验证？** 证明这项变更的测试、夹具和文档跟它一起交。可以独立验收、回退或发布的改动应拆开；如果拆分会留下行为不完整或无法验证的中间版本，就保留在一张 PR。

- **4thGraph 平台**：编译器、Forth 语言、CPN、ABI、测试框架和测量。能用中立夹具说明通用行为时，优先用中立夹具。
- **Verifier 项目**：曲线实现、编码、特定验证优化和该版本的证据。确有跨项目复用合同的改动，再单提平台或公共库 PR。
- **SPV Token 应用**：铸造、转移、销毁、溯源策略及应用验收。发现平台或 verifier 缺口，单提依赖 PR，再从应用 PR 引用。不能因为一个例子跑通，就把它的策略写进公共接口。

### 分支与目标

| 改动 | 典型分支 | 目标 |
| --- | --- | --- |
| 编译器、语言、ABI、CPN、测量和测试 | `feat/compiler-<topic>`、`feat/cpn-<topic>`、`feat/abi-<topic>` 或 `fix/<topic>` | 可独立验收则进 `main`；需要联调则进 `dev` |
| 某个 verifier 项目 | 原项目分支，或 `feat/<curve>-<topic>` | 可独立验收则进 `main`；需要联调则进 `dev` |
| SPV Token 规则、接入或回放 | `feat/spv-token-<topic>` | `spv-token/develop`；独立拆出的平台改进才指向 `main` |
| 不依赖实现改动的文档 | `docs/<topic>` | `main` |

这是分流约定，不要求重命名旧分支。在已有工作进行时，用独立分支和工作树承载彼此独立的变更。只有真实依赖才做叠栈：子 PR 指向父分支，写清顺序（例如 **ABI → verifier 适配 → Token 接入**）。父 PR 合入后，调整子 PR 目标、核对净改动与评审时一致，并在新基线上复验。GitHub 显示无冲突不等于可直接合入。

### 合并主线与开发槽位

`main` 承接验收过的改动和发布。`dev` 是通用集成开发线，接收仍需组合验收的平台与 verifier 改动；向主干推进的是有独立范围与可复验证据的增量，不默认整条合。SPV Token 在明确应用验收之前继续留在 `spv-token/develop`。停做实验和归档资料不进入 `dev`。

每个临时开发槽位只承担一个 Issue、方向、负责人、基线和可复核的验收。编译器／DSL 槽位管语言与下沉，CPN 与工具槽位管可执行的布局对照，verifier 按曲线或公共接口分槽，Token 槽位管应用行为。不要为看板分类提前建空分支。

每个槽位都要有明确结论：合并并回读目标，或按已替代／放弃关闭。仅在独有证据有明确使用者时保留不可变归档。验证合入结果或归档可恢复后才删除远端任务分支，不动用户的脏工作树，不改写合并主线历史。

### Issue、分支与 PR 的关联

- Issue 标题用 **方向 / 模块：可验收结果**。`Compiler / DSL`、`Compiler / CPN`、`Compiler / ABI` 同属 Compiler／工具链；其他方向用 `Verifier / 曲线或接口` 或 `SPV Token / 模块`。正文写目标线、验收证据和真实依赖。
- 开工才建分支，用 `feat/<模块>-<Issue号>-<简短结果>`，修复和文档分别用 `fix/…`、`docs/…`。例如 `feat/cpn-198-layout-comparison`。每张 PR 一个主任务、一个目标。部分交付／联调用 `Refs #198`，真实前置用 `Depends on #N`，替代用 `Replaces #N`。只有最终目标满足整张 Issue 的验收才用 `Fixes #N`。Milestone 跟踪阶段验收，不代替分支状态。

### PR 状态流转

| 状态 | 何时进入与退出 |
| --- | --- |
| Draft | 实现、前置或必要证据未齐；范围、目标、依赖和结果可评审时转 Ready。 |
| Ready for review | 可以评审，不等于可以合并。小修继续评审；范围或基线重大变化、必要证据失效则退回 Draft。 |
| Merged | 精确提交与目标通过必要复审和验证，已回读目标。整张 Issue 验收满足才关闭 Issue；核完依赖再退役源分支。 |
| Closed without merge | 已替代或放弃；写明理由和替代／证据入口，保全所需证据后退役。 |

Draft 和 Ready 在 GitHub 都是 Open。前置阻塞写进 PR 正文，不另造状态。

### 每张 PR 记录什么

1. **范围**：所属层、关联 issue、预期行为和不做什么。
2. **基线和依赖**：目标分支、前置 PR 和顺序。探索性候选保持 Draft。
3. **证据**：准确提交、复现命令、实跑与跳过项、观测结果。区分宿主单测、离线 Script 回放、节点回放和 regtest 入块。优化须先对齐输入和保证，再比成本。
4. **替代和兼容**：说明是否改变已发布的锁、ABI 或夹具。替代旧 PR 时列清已迁和未迁内容；确认必须保留的内容都有归宿后再关闭旧 PR，保留历史。

优先让评审者能一眼看清结果，不设机械的行数上限。用[文档维护指南](docs/maintaining-docs.zh-CN.md)和 [PR 模板](.github/pull_request_template.md)。双语内容英文在前、中文在后。
