# Install 4thGraph

[简体中文](install.zh-CN.md) · [Documentation index](README.md)

Use `4thg` to compile Forth contract rules to Bitcoin Script and supported Forth code to WebAssembly. Run it from a terminal, CI, or a script. The Codex skill guides you through writing Forth, building contracts, and replaying test transactions.

## Standalone executable

The native build packages an executable with its runtime and pinned chain-gang. The manual **Build compiler binaries** workflow targets Ubuntu 22.04 x86_64 and macOS 15 arm64, using the same compiler wheel for both. For a same-repository review branch, the `build-compiler-binaries` label requests a build. Each platform's CI artifact contains a tarball, its checksum and a smoke-test receipt. The macOS trial package uses ad hoc signing.

Check the checksum, extract the archive, and run `./4thgraph/4thgraph`. Keep the `_internal` runtime beside the executable. Examples that invoke `4thg` use the [Python-installed command](#cli).

```sh
shasum -a 256 -c 4thgraph-*.tar.gz.sha256
tar -xzf 4thgraph-*.tar.gz
./4thgraph/4thgraph --version
./4thgraph/4thgraph inspect contract.fth
./4thgraph/4thgraph build contract.fth --entry lock --optimize safe
```

Use `--kind script-builder` for a parameterless Script constructor. `build --request FILE` accepts JSON with schema `4thgraph.build-request/1`, `source`, `entry`, and optional `kind`, `bindings` (hex by name), and `options`. A filename resolves relative to the request file. Pass `-` to read from stdin and resolve filenames from the working directory. JSON requests, experiment reports, and fixed plans reject duplicate keys at any depth. New compiler entry points return one JSON document, with source positions when the frontend identifies them. Python callers can use `fourthgraph.compiler.api.BuildRequest` and `build`.

Use `4thg build source.fth --kind wasm --output build` to generate an executable WebAssembly module, its ABI, and a hash manifest. Install the pinned Wasmtime build dependency in the same Python environment before running this target. [WASM Forth syntax](language/syntax.en.md#wasm-target) · [Build dependency](../tools/requirements-linear-wasm.txt)

A WASM build request can include `options.script_templates` to publish Script templates in the same directory. Each item names a parameterless ScriptBuilder `entry`, its Forth `source` relative to the request file, and an artifact `name`. The compiler records `OP_RESERVED` instructions as link slots in `<name>.slots.json` alongside `<name>.script`. An optional eight-byte ASCII `storage_tag` emits `<name>.zlib` containing the same Script and delta-encoded slot offsets. [ML-DSA build request](../projects/ml-dsa/build-request.json)

```sh
./4thgraph/4thgraph experiment run tuning.json > report.json
./4thgraph/4thgraph experiment pin report.json --candidate "$CANDIDATE_ID" > selected.json
./4thgraph/4thgraph build --plan selected.json
./4thgraph/4thgraph validate-spend spend.json
```

Use `validate-spend` to replay a serialized test transaction offline against its supplied parent transactions. The request uses schema `4thgraph.spend-request/1`. Supply `transaction_hex`, `parents` as an array of complete parent transaction hex strings, `utxo_heights` in input order, and integer `spend_height` and `activation_height`. Exit codes are 0 for acceptance, 3 for a script or transaction rejection (such as outputs exceeding inputs), 2 for a request error, and 1 for an engine error (including installation or execution failures). The receipt records the supplied heights and the engine's source commit. Use the regtest tools to exercise node admission and confirmation.

For shared verifier fixtures, run the Python CLI in an isolated environment with the [Chain-gang 0.14.0 pin](../tools/requirements-verifier-replay.txt). The [reference Cargo.lock](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/tools/chain-gang/0.14.0/Cargo.lock) has SHA-256 `b04ea9ffb711e8b3da9f3b403b986a1f9fa34ce3ac70189665fe6981eeaade83`. The CLI checks installed version and Git commit. It does not attest the build's lockfile. A mismatched installation exits with 1. Chain-gang alone decides the Script verdict. Keep any reproducible discrepancy with BSV Node as a Chain-gang regression with the identical request and heights.

The [fixture helper](../src/fourthgraph/benchmark/verifier_fixture.py) uses creation/spend heights 120/121 and Chronicle activation 200 for Genesis or 119 for Chronicle. Use `replay_matrix(locks, witnesses, era=...)` for one transaction-independent witness per statement. For transaction-bound witnesses, assemble each spend before calling `replay_request(parent, spend, era=...)`. Only a Script rejection counts as a rejected crossed witness.

The [installer](../tools/install-verifier-replay.sh) verifies the archived lock digest and supplies the missing lock in pip's temporary Git checkout. Maturin runs with `--frozen`. pip writes the PEP 610 Git commit itself. Installing a local wheel records archive provenance and fails the CLI commit check. Installing the Git requirement alone leaves Cargo resolution unpinned.

Run from the repository root with Python 3.14, Git, curl, shasum, uv and Rust. The tested path uses populated uv and Cargo dependency caches and network access for Git and the lock download. With an empty cache, first install the Python prerequisites below without `--offline` and run `cargo fetch --locked` in a separate checkout of the pinned Chain-gang revision containing the verified lock. The following pair uses the neutral Genesis case in [the fixture tests](../tests/test_verifier_fixture.py).

```sh
python3.14 -m venv workspace/verifier-replay
. workspace/verifier-replay/bin/activate
uv pip install --offline maturin==1.16.0 requests==2.34.2 python-bitcoinrpc==1.0 cryptography==50.0.0
sh tools/install-verifier-replay.sh
export PYTHONPATH=src:.
python - <<'PY'
import json
from pathlib import Path
from fourthgraph.benchmark.verifier_fixture import replay_matrix

values = {1: b"\x51", 2: b"\x52"}
locks = {k: v + b"\x9d\x51" for k, v in values.items()}
for statement, witness, request in replay_matrix(locks, values, era="Genesis"):
    if statement == 1:
        Path(f"workspace/fixture-1-{witness}.json").write_text(json.dumps(request))
PY
python -m fourthgraph.cli validate-spend --verifier-fixture workspace/fixture-1-1.json
python -m fourthgraph.cli validate-spend --verifier-fixture workspace/fixture-1-2.json
```

Expect exit 0 (`accepted`) then 3 (`rejected`, Script diagnostic `Numbers are not equal`). Exit 1 or 2 fails this check. These two calls exercise the installation and Script execution only. They do not establish proof coverage or byte-identical wheels.

<a name="strip-wasm-names"></a>

## Strip WebAssembly debug names

`--strip-wasm-names` removes the optional `name` custom section from
`contract.wasm`. The package keeps the same exports, ABI, and any BSV
Script templates. The section's symbolic names are useful when debugging.
Run this example from the repository root.

```sh
4thg build projects/ml-dsa/forth/wasm/verify.fth --kind wasm \
  --strip-wasm-names --output workspace/ml-dsa-stripped
```

For request files, `options.strip_wasm_names` takes a JSON boolean and defaults
to `false`. It is available only for `kind: "wasm"`. When enabled,
the build receipt includes `package.wasm_options: {"strip_names": true}` and
the generated `manifest.json` includes the same `wasm_options` object.

To measure the difference, save two build requests and vary only this option.
The example copies the full ML-DSA package request and adjusts its Forth source
paths for the new request directory. [Compare builds and spends](benchmark.md#compare-builds-and-spends)

```sh
mkdir -p workspace
wasm_compare=$(mktemp -d workspace/wasm-name-compare.XXXXXX)
jq '.source |= "../../projects/ml-dsa/\(.)" |
    .options.script_templates[].source |= "../../projects/ml-dsa/\(.)"' \
  projects/ml-dsa/build-request.json > "$wasm_compare/default.json"
jq '.options.strip_wasm_names = true' "$wasm_compare/default.json" > "$wasm_compare/stripped.json"
cat > "$wasm_compare/compare.json" <<'JSON'
{
  "schema": "4thgraph.compare-request/1",
  "baseline": "default",
  "variants": {
    "default": {"build": "default.json"},
    "stripped": {"build": "stripped.json"}
  }
}
JSON
4thg compare "$wasm_compare/compare.json" --output "$wasm_compare/builds" \
  > "$wasm_compare/report.json"
jq '.comparisons.stripped.artifacts | {wasm, abi,
    templates: (with_entries(select(.key | startswith("template:"))) | map_values(.status))}' \
  "$wasm_compare/report.json"
```

The ML-DSA build reduces `contract.wasm` from 13,238 to 9,739 bytes. The report
shows the different WASM hashes and identical ABI and BSV template artifacts.
In a separate Wasmtime replay, the stripped module matched all 45 pinned NIST
ACVP cases across the three ML-DSA parameter sets. [ACVP replay instructions](../projects/ml-dsa/docs/developer.en.md#forth-wasm)

## CLI

Use Python 3.11 or later on macOS or Linux. From the root of a 4thGraph checkout, run:

```sh
python3 tools/install.py
export PATH="$HOME/.local/bin:$PATH"
4thgraph --version
4thgraph --capabilities
```

This installs `4thg`, `4thgraph`, `4thgraph-report`, `4thgraph-circuit`, and `4thgraph-verify` in `~/.local/bin`. `4thg` and `4thgraph` run the same compiler CLI. Use `--prefix /path/to/prefix` for a different destination. The commands bundle the compiler modules and standard library sources. Script and Circom source builds run outside the checkout with Python alone. Proof builds that use Circom or snarkjs also need Node.js and npm. Run the installer again from the desired revision to upgrade. To uninstall, remove the five commands from the chosen prefix's `bin` directory.

From the repository root, compile the example word and inspect its stack signature, bytecode, and rewrites:

```sh
4thgraph projects/workflow-examples/example.fth --entry inc --optimize safe
```

For a transaction plan, pass the Forth source, a JSON mapping of signing roles to compressed secp256k1 public keys, and a 32-byte hexadecimal task ID. For example, set `TASK_ID` to the task ID for the build and run:

```sh
4thgraph contract.fth --mode auto --target both --explain \
  --keys keys.json --task-id "$TASK_ID" > build.json
```

Use `--mode fused` to require a single post-deployment spend, or `--mode split` for independently submitted work steps. Transform a saved replay into a decision report with:

```sh
4thgraph-report replay.json --output-dir decision
```

Use the same checkout revision for the CLI and skill. Use `4thgraph-circuit` to emit Circom and `4thgraph-verify` to build a `relation:` declaration. Run funded replay with the checkout's [regtest workflow](toolchain.md#复放与编译), BSV Node, and the pinned chain-gang build. [Syntax book](language/syntax.md) · [Verification paths](language/stdlib.md#verification-paths)

Run `4thgraph cpn --help` for staged work. Use `plan` to compare layouts and stage proof backends, `tune` to compare lowering profiles, and `replay` and `verify` to produce and check a funded-test receipt. [Runnable CPN guide](../skills/4thgraph/references/cpn.md)

Install the Python package from the checkout when developing against the SDK or Python API:

```sh
python -m pip install -e .
```

Run `bash tools/setup-workspaces.sh` to initialize the local build, cache and log directories.

## Codex Agent Skill

Copy the skill directory into your user skill location from the 4thGraph checkout:

```sh
mkdir -p "$HOME/.agents/skills"
cp -R skills/4thgraph "$HOME/.agents/skills/"
```

For one application repository, copy it into that repository's `.agents/skills/` instead. In Codex, invoke `$4thgraph` and provide your Forth source or requirements. For example, ask it to compile the same source in fused and split modes and explain the different transaction boundaries. The skill can use the installed CLI or run the compiler from the 4thGraph checkout. If the skill does not appear, reload Codex. [Codex skill discovery](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills)

See the [skill workflow](../skills/4thgraph/SKILL.md) and [language specification](language/specification.md) for authoring and optimization details.
