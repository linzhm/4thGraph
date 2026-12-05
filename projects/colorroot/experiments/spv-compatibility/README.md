# SPV Token proof compatibility and replay

[ColorRoot protocol](../../docs/spec.en.md) · [ColorRoot SDK](../../docs/sdk.en.md)

The Demo-70 candidate was rebuilt from SPV Token commit `2a446174146e424d3b3153c06b69f2e7b14a3299` with the 4thGraph linker at `51645882ee4af490c303a714197d1181af29165b`. Circom 2.2.3 emitted 224,295 constraints and four public inputs. The R1CS and test VK digests matched the published candidate. snarkjs 0.7.6 ran the P18 setup and two fresh proofs. Setup took 82.97 s. Witness generation and proving took 7.31 s and 6.65 s. Independent snarkjs and chain-gang checks accepted both spends. [Upstream build and parameters](https://github.com/linzhm/4thGraph/blob/2a446174146e424d3b3153c06b69f2e7b14a3299/projects/spv-token/acceptance/README.md#re-spend-an-issued-output-with-a-second-required-proof)

The long-script profile on an isolated BSV Node 1.2.3 accepted every input of both payments and rejected the missing and swapped proofs on the second payment. The default profile timed out on the valid proof inputs. Node validation used explicit prevouts and Script RPC on the empty regtest chain. The two payments were 287,905 B and 286,935 B.

| Payment | Token carrier in | Proof funding in | Actual output satoshis | Miner fee |
| --- | ---: | ---: | --- | ---: |
| 30 → 18 + 12 | 3,000 | 1,000 | 1,700 + 1,200 | 1,100 |
| 18 → 18 | 1,700 | 1,000 | 1,600 | 1,100 |

Each Demo-70 spend allocates 100 carrier satoshis to the miner fee. ColorRoot's chosen budget preserves its fixed carrier and accounts for the full miner fee in the ordinary sponsor role. The Demo-70 circuit fixes the actual input vector at two slots and authenticates the current spend view. The fresh fixture's predecessor recursion status is `not_run`.

The separate SPV Token recursive components at `11c919ab9f87de22ddbbb94bf701f61f6ab2d874` solved the mixed-parent opening test with two real predecessor proofs and the one-parent wire-conservation test, which rejected the extra-unit control. Those outer constraint checks support reuse of the parent-binding and recursive-verification components. The issuance base, candidate transaction roles and matched ColorRoot proof parameters remain required for a fresh ColorRoot provenance receipt. [Recursive component source](https://github.com/linzhm/4thGraph/tree/11c919ab9f87de22ddbbb94bf701f61f6ab2d874/projects/spv-token/recursion/continuity)

With the pinned chain-gang dependency installed, replay the archived requests through the current 4thGraph input verifier.

```sh
PYTHONPATH=src python projects/colorroot/experiments/spv-compatibility/replay_demo70.py
```

The archive contains the finalized spend requests, upstream prover summary and independent Node reports from the fresh test run. [Demo-70 evidence](../../versions/v0.1.0/demo70-continuation.json.xz)
