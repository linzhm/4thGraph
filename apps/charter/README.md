# Charter integration

[简体中文](README.zh-CN.md) · [Protocol and historical evidence](projects/spv-token/README.md)

Run the original project commands from **apps/charter**. The application tree
comes from [charter/dev at 7c5a07f1](https://github.com/linzhm/4thGraph/tree/7c5a07f1fd88e94d98b27e783152ace9198f42f6/projects/spv-token).
Its sibling directories preserve the Python modules packaged by the standalone
builder, the Script engine requirements and the SHA-256 circuit include.
They are private to this app. Keep them off the platform import path.
Historical instructions referencing other repositories, platform tools or
optional backends still need those dependencies.

## Offline checks

From the 4thGraph root with Python 3.12, run in a subshell:

```sh
(
  set -e
  cd apps/charter
  export PYTHONPATH=.:projects/spv-token/client:projects/spv-token/reference:projects/spv-token/recursion:projects/spv-token/examples:projects/groth16/reference
  python3 -BS -m unittest test_offline_contracts test_testnet_desktop test_testnet_arcade test_testnet_probe
  out=$(mktemp -d)
  python3 -IS projects/spv-token/client/build_cli.py --output "$out/charter" --sha256
  python3 -IS "$out/charter" testnet-desktop fixture
  python3 -IS "$out/charter" testnet-arcade fixture
)
```

The Desktop fixture validates compressed public points with Python's standard
library. Signing still requires its own dependencies. Callers of
`LifecycleProver.prove` must supply `statement=policy.statement(openings, action)`.
The interface test stops at witness preparation. It does not generate a proof.

The offline build measured SHA-256
`6d4fb1911d81832022bd8e32bb6d17cfd88e59b5ad9ca53b66f629c81d449515`.
The [earlier build](https://github.com/linzhm/4thGraph/pull/381) at the original
source pin has SHA-256 `25424533d3e2b3e5cfdb868636f7e2e36579cfdcfc2bb161cd58b309eff82a40`.
The unsigned reference output remains `9361865384d24b8062c1b8a4dde8011ff88b733952bf50ef2636ad866a24f499`.
These checks cover local integration only. Live wallet use, public settlement,
fresh proofs and native integration with the current platform SDK remain separate.
