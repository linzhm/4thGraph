<!-- Generated from manifest.yaml with Copier. -->

# SP1 Core verifier components v0.5.0

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md) · [Versions](versions/index.json)

## Developer resources

Compile the SP1 Core public statement, transcript through zeta, and local lookup sum check to BSV Script for a pinned Fibonacci guest. The upstream CPU SDK verifies the accompanying Core receipt.

[Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks)

| Entry point | Purpose |
| --- | --- |
| `Offline Script replay` | [reference/verify.py](reference/verify.py) builds and replays the transcript through zeta with independently selectable local passes. |
| `Upstream CPU replay` | [reference/host.sh](reference/host.sh) verifies the archived native Core receipt and can export the transcript through zeta. |
| `Independent acceptance` | [reference/check_acceptance.py](reference/check_acceptance.py) checks every layout against a distinct SDK-verified fixture. |
| `Offline regression suite` | [Regression tests](docs/verification.en.md#offline-regression-suite) rebuild both recorded statements across 16 layouts and execute the transaction readback for two layouts. |

## Algorithm and execution

[Verification profile and boundary](docs/verification.en.md) specifies the exact ELF, public statement, packet and challenge schedule.

## Reproduce the checks

```sh
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py --zeta --shared-modulus --pass deferred-sbox --pass bounded-linear --pass stack-schedule
PYTHONPATH=src:projects/sp1-core-verifier/reference python3 -m unittest discover -s projects/sp1-core-verifier/tests -v
```

[Reproduce the checks](docs/verification.en.md#reproduce-the-checks) with the existing compiler and the pinned optional upstream host dependency.
