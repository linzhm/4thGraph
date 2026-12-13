<!-- Generated from manifest.yaml with Copier. -->

# Stwo Circle FRI verifier v0.1.0

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md) · [Versions](versions/index.json)

## Developer resources

Replay a fixed Stwo 2.3.0 square AIR profile with native PCS openings and Circle FRI checks in BSV Script.

[Protocol](docs/spec.en.md) · [Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks)

| Entry point | Purpose |
| --- | --- |
| `stwo-fri-lock` | Compile the selected v0.1.0 FRI-only baseline. |
| `stwo-pcs-fri-lock` | Compile the fixed PCS-to-FRI Forth source with `4thgraph script-build`. |
| `reference/verify_pcs.py` | Generate Forth and a push-only witness, or replay the archived PCS fixture offline. |
| `stwo-air-fri-lock` | Compile the experimental square AIR statement after checking its native transcript and OODS relation. |
| `stwo-air-circle-challenge-lock` | Compile the square AIR candidate with the Circle fold challenge drawn at Script runtime. |
| `stwo-air-fri-challenges-lock` | Compile the candidate with both FRI fold challenges drawn in Script. |

## Algorithm and execution

Script authenticates four M31 values in the PCS tree, computes the opening quotient over QM31, and authenticates and folds the native FRI layers. [PCS binding and encoding](docs/pcs.en.md) · [FRI-only baseline](docs/spec.en.md)

## Reproduce the checks

Use Python 3.11 or later from the repository root. Independent Script replay uses the pinned binding in `tools/requirements-chronicle.txt`.

```sh
mkdir -p workspace/stwo-445 && PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/verify.py generate --output workspace/stwo-445/verifier.fth --unlock-output workspace/stwo-445/unlock.bin && PYTHONPATH=src:. python3 -m fourthgraph.cli script-build workspace/stwo-445/verifier.fth --entry stwo-fri-lock --output workspace/stwo-445/lock.bin
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/verify.py check
```

The fixed-profile matrix covers two native proofs, five reproducible lock identities and independent offline Script controls. [Test matrix](docs/test-matrix.en.md)

The experiments use a nominal one-bit profile. Script checks authenticate openings and verify FRI folds for a fixed statement. AIR/OODS and parts of the transcript are specialized at build time. [Verification boundary](docs/runtime-line.en.md)

Version records pin the generated lock's size and SHA-256. The project tests rebuild each lock and compare those values. [Version catalog](versions/index.json)

The feasibility note separates one-time transcript costs from per-query paths and measures a fused-addition trial. [Direct Script byte budget](docs/feasibility.en.md)

The v0.5.0 candidate adds the runtime line draw after the Circle draw with the same native AIR fixture. [Runtime boundary and measurements](docs/runtime-line.en.md)

The v0.4.0 candidate moves the Circle fold challenge into Script and reuses the square AIR's native proof and unlock. [Runtime task and measurements](docs/runtime-circle.en.md)

The v0.3.0 experiment checks a neutral Stwo AIR transcript at build time and authenticates both trace and composition openings in Script. [Square AIR experiment](docs/air.en.md) · [Replay record](versions/v0.3.0/replay.json)

The v0.2.0 PCS experiment has its own build and replay commands. [Experimental version manifest](versions/v0.2.0/manifest.json)

Pinned Stwo accepted the native proof. The local evaluator and chain-gang both accepted the PCS fixture and rejected nine opening controls. [Native regeneration and replay](docs/pcs.en.md#reproduce) · [Replay record](versions/v0.2.0/replay.json)

## Script sizes

The v0.2.0 lock is **221,111 B** and the push-only unlock is **242 B**, including a 240 B packet. [Measurements](versions/v0.2.0/replay.json)
