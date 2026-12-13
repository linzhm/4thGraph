# 4thGraph compiler and application architecture

[简体中文](architecture.zh-CN.md) · [Forth baseline](language/README.md)

4thg compiles Forth smart contracts into Bitcoin Script for BSV. For supported workflows it also produces a transaction plan. The source defines how a contract computes values, carries state forward, and assigns signing roles. It also defines which steps must run together or can be submitted separately. The compile target sets the transaction versions, chain rules, signing coverage, and cost objective.

| Layer | Responsibility |
| --- | --- |
| Forth and standard library | The [Forth baseline](language/README.md) defines source semantics, syntax, and public words. PELS is a family of transaction commitment templates. R1 is an owner-authorization example that binds a public-key hash and verifies a signature for the current spend. |
| Compiler and planner | Type-check Forth, choose a supported transaction layout, and specialize calls where the compiler can establish their input constraints. Emit exact Bitcoin Script bytes and build metadata. The WASM target emits an application module, ABI, and manifest. |
| Assembler and wallet | Bind the plan to actual parent outputs, prepare the selected path's signing material, obtain host authorization when required, and assemble its witness. Consume the exact Script and manifest selected at compile time. The wallet may use a paired project WASM module. |
| Local replay and node runs | Exercise calculations with fixed inputs and replay complete spends against their actual parents using the pinned chain-gang engine. Record BSV node admission and confirmation from node runs. |

## Development and tuning

Start with the highest-level Forth and freeze its semantics, target, dependencies, and acceptance fixtures. Explore choices independently so each effect can be attributed. Axis A compares formula passes and bounded pass orders with source and module bindings fixed. Axis B compares Forth algorithms that satisfy the same contract with the compiler plan fixed. Call-site selection compares eligible implementations with high-level source and internal passes fixed. Transaction layout compares eligible transactions and witness layouts under the same coverage contract. An Agent chooses a bounded batch in each space. Fixed evaluators decide validity and report measured costs. Combine shortlisted choices when their dependencies and contracts are compatible, then rerun the same caller or complete spend.

The typed AST and dependency graph record how a result arises. Record a separate hash for the source snapshot, normalized constraints, build plan, exact linked Script, and emitted fragments. A byte hash identifies an artifact. Its source and build records explain which changes produced it and permit replay. Keep multiple plans traceable even when they emit identical bytes.

Workload-specific acceptance covers wide integer arithmetic, repeated hashing, and curve calls. [Optimization paths and replay](optimization-paths.md)

### Compiler optimization stages

The compiler groups implementations under `compiler/formula`, `compiler/script`, and `compiler/kernels`. The `fourthgraph.cli` package dispatches build and validation commands. Legacy module imports resolve to the same implementations. Experiment fingerprints use relative package paths and their source digests, including when those digests are shipped in a frozen binary.

1. The Forth frontend checks stack effects and ranges and registers compiled fragments. Formula rewriting operates on bounded [formula IR](../src/fourthgraph/compiler/formula/ir.py), including source locations and inferred intervals. [Ordered rules](../src/fourthgraph/compiler/formula/rewrites.py) consume this IR. [Formula lowering](../src/fourthgraph/compiler/formula/lowering.py) applies the selected rules and emits the explicit or automatically selected terminal schedule.
2. [Script graphs](../src/fourthgraph/compiler/script/graph.py) track value identity, dependencies and proven local alternatives. They select a legal order and can stream ordered packet reads without copying the original packet. [Call-site binding](../src/fourthgraph/compiler/kernels/call_sites.py) links eligible library fragments and records their byte spans in the composed Script.
3. [Stack layout](../src/fourthgraph/compiler/script/layout.py) emits ordered operations for formulas, typed locks and assertion graphs. It tracks last uses, preserved operands, and result order. Each caller selects which scheduling options are admissible. [Bytecode peepholes](../src/fourthgraph/compiler/script/peephole.py) operate on emitted instructions and preserve push boundaries. The formula trace reports physical operand order and exact byte spans from the emitter.
4. The [experiment runner](../src/fourthgraph/benchmark/experiment.py) handles candidate budgets, independent evaluation, and ranking. It can share a receipt for identical Script within a frozen snapshot while retaining each plan's provenance. When full spends are enabled, selection measures funding plus spend bytes under the fixture's resource budget.

Experiment snapshots include the compiler source fingerprint. Replay a saved report on the compiler snapshot it records. To compare compiler revisions, run the same request on both snapshots and compare Script bytes, source spans, verdicts and costs.

### Select implementations at call sites

Forth names the operation through a public word. After resolving the word and its input facts, the compiler binds each call site to a registered implementation, then optimizes its graph, schedules its stack, and links it. Two calls to the same word can bind different implementations. Evaluate specialized kernels for known constants, ranges, or coordinate representations, shared representations across adjacent calls, and alternatives for unrolling, table lookup, or reusing intermediates in repeated calls. The first slice selects a specialized kernel at an individual call site.

- **Operation and implementation contracts.** Identify the public word by its semantic operation and argument domain. Point addition, for example, identifies its curve, field, and result equivalence. Register each implementation's version and digest, input and output representations, stack effect, applicable targets, preconditions, and observable failures. Record the source location and expansion instance of a call and include representation adapters or guards in the candidate when needed. Preserve any result encoding the caller can observe.
- **Optimization paths and composition.** Match the signature scheme and curve independently. ECDSA verification on P-256 and on secp256k1 resolves to separate curve paths. General arithmetic rules can apply inside the selected kernel when its semantics and ranges meet their preconditions. Each plan selects one implementation path per call site or region. Choices that cover the same region are alternatives, and a guarded implementation counts as one path containing all its branches. Combine candidates for regions the program actually uses when their representations, input and output contracts, and required coverage are compatible. Then link, verify, and measure the combined result again.
- **Check eligibility before costing.** Constants and table construction, runtime checks that dominate the call on the relevant path, and ranges derived from those facts can prove preconditions. Declarations state constraints and input distribution hints guide exploration. Eligibility requires verifiable evidence. Keep the general implementation when the facts are insufficient. A guarded specialization must cover the other paths and preserve edge behavior. Include the kernel, conversions, guards, extra stack slots, static expansion count, and repeated data in estimated costs. Count executions by path. Shortlist with estimates, then measure linked Script, stack peaks, compile time, and whole-transaction paths where applicable.
- **Plan and receipt.** Record the call site, semantic operation, evidence, candidates and exclusions, and selected implementation version and digest. Link the existing formula and stack plans, exact Script, and receipt. An Agent can suggest what to compare, and the fixed evaluator decides the verdict. Replay the fixed bindings so builds from the same source can be traced to their different module choices.

The repository already has a project-level P-256 example. R1's split-table construction proves `Z=1` for nonzero fixed-generator entries and handles infinity separately at index zero. Joint-table entries containing the variable point lack the same proof, which excludes that affine substitution. The recorded `split-4-affine-g` comparison saves 448 B in the lock and adds 128 B to the OTDA reconstruction program, so measure the complete target after a local substitution. The project compiler implements this case explicitly and provides evidence for the generic design. [P-256 scan and selection](../projects/p2pkh-r1/forth/msm_compiler.py) · [Recorded construction comparison](../projects/p2pkh-r1/forth/history.md)

For independent acceptance, use a neutral point-addition caller and reuse the standard library's complete projective addition and its affine-right implementation. Freeze the high-level Forth, compiler passes, and fixture. Give one call site proof of a finite right operand with `Z=1` and another call site insufficient evidence or a possible infinity operand. Compile both the general and specialized bindings at the first site, and verify that the second excludes the specialized binding. Also verify rejection when a plan supplies a kernel for the wrong curve or two bindings for the same site. Check each eligible path against an independent group result, including equal points, inverses, infinity, representation conversions, and stack effects. Rerun the complete spend with the same caller and pinned chain-gang, recording exclusions and a replayable binding plan. [Existing standard-library point addition](../src/fourthgraph/stdlib/secp256k1.fth)

Optimize methods with interacting regions through bounded ordered pairs. A method declares its scope and prerequisites and applies to the current state. A 5×5 experiment applies the row method before the column method and records the reverse order as a separate cell. Use another frozen seed to compare methods with a shared prerequisite. Keep plan identity even when both paths emit the same artifact, and reuse verification when the exact linked bytes and fixture agree. Rank the verified spend by target. [R1 matrix example](optimization-paths.md#r1-ordered-method-exploration)

An explicit experiment can continue beyond pairs. It expands legal methods from each state until there is no new state or a budget is reached. Deduplicate expansion using the complete state that determines future applicability, such as bindings, representation and proven facts. A report keeps converging edges and can replay the experiment under the same budget.

The shared `4thgraph SOURCE --entry WORD` command compiles with the pinned compiler and explicit options such as `--optimize safe`. The experiment layer can propose ordered plans. A fixed plan records the compiler version, source and imports, exact method order, and expected artifact hashes. Replay applies only that sequence under the same prerequisites. R1's project directory owns its curve-window choices, transaction byte objectives, plans, and fixtures. Its project entry point combines these with the shared compiler and ordered plan executor. [R1 fixed plans](../projects/p2pkh-r1/forth/README.md#同一份-baseline-lock-的自动选型)

## CPN planning and verification

A typed Forth program supplies one logical colored Petri net (CPN). A place defines the state carried by a token, its encoding, and its provenance. A transition specifies the required authorization, predicates, and observable effects. The staged planner compares transaction layouts and can assign a backend and role to each transition in a named path. The two-stage linker can compose independent proofs by checking the same intermediate against the actual inputs and ordered outputs. Nested proof dependencies stay in the report until a backend can enforce the claimed dependency. The SPV Token design starts with CCTP's accepted transactions and uses their actual parent outpoints and ordered outputs as a common acceptance fixture. [Named paths](design/README.md#named-paths-and-proof-dependencies) · [SPV Token compilation design](design/README.md#spv-token-cpn) · [Runnable CPN examples](../projects/workflow-examples/README.md#compile-and-replay-a-cpn)

Use the logical CPN as the program structure. A Forth word supplies the local computation of a transition. A typed place links the producer's output port to the consumer's input port. The planner selects how that value travels in a concrete layout. A fused input can use the stack, and a serial layout uses a successor UTXO whose actual prevout and encoded state the consumer checks. The workbench shows both graphs and the fields carried by a replayed output. [Workbench guide](../skills/4thgraph/references/cpn.md#explore-the-workbench)

The logical model supports multiple typed ports, token multiplicities and cycles. The offline editor saves node requirements with the model. The bounded analyzer explores token counts and states its assumptions and cutoffs. The current lowering accepts a single public state chain, authorizers and supported proof or witness policies. It rejects additional requirements and graph shapes until a linker can enforce them. A CCTP archive adapter reconstructs actual transaction and outpoint relationships for inspection. [Model, lowering and archive commands](../skills/4thgraph/references/cpn.md#explore-the-workbench)

Check graph reachability, authorized continuations, and declared exits under the stated bounds and participation assumptions. A transfer loop can operate indefinitely. A concrete transaction dependency cycle or a constructor cycle that requires recursively inlining complete locks excludes that build. Also check whether the lock, the witness, or the history required for the next spend grows on each turn. A bounded successor template still needs bounded provenance evidence.

Each candidate maps source assertions to their emitted checks and to the source of each authenticated operand. A cut within a transaction retains common input and ordered output commitments. A cut across transactions carries the authenticated state through an actual continuation UTXO and preserves declared submission and recovery rules. After eligibility checks, rank the whole spend path, including funding and reconstruction. Pin the selected plan, circuit and public ABI where applicable, verification key, exact locks, and independent replay results. Backend selection at spend time requires branches that the deployed lock already authorizes. [Candidate exploration and reports](design/README.md#cpn-exploration-and-report)

## Build and spend boundary

- **Standalone compilation.** `4thgraph SOURCE --entry WORD` emits the Script bytes, stack signature, and build metadata such as source and artifact hashes.
- **Workflow builds.** The build report describes the selected layout, transaction graph, and output Script. Use `--cpn-plan` to export the canonical transaction plan.
- **Forth WASM builds.** `4thg build --kind wasm` compiles supported Forth exports to a module with a linear-memory ABI and an artifact manifest. [WASM target](language/syntax.en.md#wasm-target)
- **Wallet project bundles.** A versioned bundle pairs the exact lock template and instruction listing with a WASM module, manifest, and executable fixtures. The manifest records template parameter slots and signing anchors where applicable. The bundle's verification run produces a test receipt.

The wallet module uses actual prevouts and the selected named path through `recognize`, `prepare_spend`, and `build_script_sig`. The optional `build_script_pubkey` operation constructs an output's Script from approved parameters. The host checks the request and signs when required. Final independent validation uses the completed transaction and its real parents. [Project Script ABI](script-sig-abi.md)

The functional profile identifies a supported family. A template version identifies the exact accepted bytes and witness layout. The candidate identifies one proposed spend. Keep approved versions available for earlier outputs and record the applicable digest algorithm, chain context, and `scriptCode` per path.

<a name="acceptance-by-independent-change"></a>

## Compiler and wallet requirements

| Area | Existing support | Requirements for extending it |
| --- | --- | --- |
| Forth baseline | The language semantics, bilingual syntax, and standard library references are indexed together. | Record the exact compiler revision and capabilities with builds. Change the relevant reference and add behavior tests when the supported source contract changes. |
| Call-site selection | The curve library has general and specialized kernels. The R1 project demonstrates selection from call-site facts. | Call sites in frozen source admit or exclude candidates based on proved facts. Fixed fixtures verify behavior and linked cost, and replay recovers the binding plan with its versions and evidence. |
| PELS compile targets | Main has a BIP143 PELS reference and staged Workflow support for BIP143, OTDA, and dual mode. | Verify an independent standard-library lock from unchanged Forth under single and dual modes and compiler auto-selection. For each path preserve its input/output commitment, signing mode, and witness identity. Extend to dynamic successors and additional eligible output shapes with their own contracts and fixtures. |
| Transaction plans | Workflow supports fused, serial, and atomic layouts within its supported shapes. | Any broader cutting rule must preserve authorization, ordering, state, and atomicity. Test real parent links, intermediate states, and required independent submissions before ranking whole paths. |
| Agent exploration and provenance | The formula compiler already exposes explicit pass sets. Existing workflow reports identify compiled plans. | Expose bounded independent source and compiler experiments with fixed verdicts and request replay. For broader cross-transaction provenance carry semantic node, plan, linked Script and receipt identities through each stage. |
| Wallet and examples | The R1 and PELS examples on main have distinct authorization and successor rules. | Verify exact Script/WASM pairing at the project boundary. Add multimode recognition, preparation, and assembly per approved path before treating a dual-mode build as a wallet package. Run R1 with test keys as an integration example. |

Link each example to its source, build command, and replay result. Use shared fixtures for compiler behavior and the corresponding versioned fixtures for payment contracts and WASM packages.

<a name="combined-acceptance-and-review-status"></a>

## Build and replay the supported workflows

PRs #86 through #90 established the baseline on `main`. The linked examples cover individual compiler and wallet behaviors. To exercise them together, build and replay from one checkout that includes the relevant implementations.

| Workflow | Example and result |
| --- | --- |
| Forth baseline and build identity | The bilingual baseline and wheel replay receipt record the commit, artifact digest, and capability list. |
| Call-site selection | The same point-addition caller covers constant bindings, the guarded path, and incompatible choices. [#93](https://github.com/linzhm/4thGraph/pull/93) |
| PELS compile targets | A non-counter static lock covers single, dual, and automatic selection. A dynamic state-label fixture replays two spends against their actual parents. [#87](https://github.com/linzhm/4thGraph/pull/87) · [#95](https://github.com/linzhm/4thGraph/pull/95) |
| Transaction plans | A three-stage source compares serial and prefix fusion, verifies parents and authorization, and checks the same terminal state. [#92](https://github.com/linzhm/4thGraph/pull/92) |
| Agent exploration and provenance | Fixed vectors verify source and pass comparisons, complete spends, stack plans, and replay. [#94](https://github.com/linzhm/4thGraph/pull/94) |
| Wallets and examples | The neutral dual-mode bundle replays both paths. The existing R1 bundle exercises host signing. [#91](https://github.com/linzhm/4thGraph/pull/91) · [#89](https://github.com/linzhm/4thGraph/pull/89) |

Run `bash tools/verify_architecture_acceptance.sh workspace/architecture-acceptance` in a clean checkout that contains the reviewed implementations. Use the existing Python, Go, Node.js WASI, and pinned chain-gang environment. The `PYTHON`, `WHEEL_PYTHON`, and `GO` variables select executables. The installed wheel takes precedence over any additional modules supplied in `PYTHONPATH`. The script replays outside the checkout and writes `acceptance.json` with evidence and wheel digests. [Combined replay runner](../tools/verify_architecture_acceptance.sh)

<a name="baseline-reviews"></a>

### Compiler and wallet examples

- Typed PELS compile targets, literal-count unrolling, and byte provenance. The standalone settlement fixture verifies both paths of the same lock. [Compiler PR #87](https://github.com/linzhm/4thGraph/pull/87)
- Bounded Agent selection and fixed evaluation with replayable formula reports. The homepage diagram and skill document the same loop. [Tuning PR #88](https://github.com/linzhm/4thGraph/pull/88)
- BIP143 ALL project WASM packages, with R1 and PELS Counter as fixture examples. [Wallet examples PR #89](https://github.com/linzhm/4thGraph/pull/89)
- Exact-byte promotion of the existing dynamic BIP143 successor into the standard library. The state-label fixture uses two linked spends. R1 consumes the same library as an integration example. [Dynamic successor PR #90](https://github.com/linzhm/4thGraph/pull/90)

From the combined review branches, one wheel supplied the formula fixtures, the WASI runtime, and both PELS library entry points. Outside the checkout, the installed package passed all 625 Bézier vectors under both plans and replayed one R1 fixture spend with chain-gang 0.13.2. [Pinned commits, build commands, and replay results](architecture-wheel-replay.md)
