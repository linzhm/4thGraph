# Coloroot fixed-policy verifier comparison

Each CR05 Groth16 statement has four 128-bit public scalars. The first two encode the policy digest, and the last two encode the ForkID `SIGHASH_ALL` view of the actual verifier input. The same approved verification key supports linking the policy scalars as constants. The verifier folds those points into the initial public-input point, and the companion constructs the two dynamic limbs from the same authenticated view. The circuit, proving key, verification key, and proof packet layout stay the same. [Existing proof build](../../acceptance/replay/proof/README.md) · [4thGraph public input sources](https://github.com/linzhm/4thGraph/blob/51645882ee4af490c303a714197d1181af29165b/src/fourthgraph/verification/bls12381/verifier.py#L137-L178)

| Linked profile | Arithmetic | Full companion lock | Proof push |
| --- | ---: | ---: | ---: |
| Approved baseline | 282,274 B | 282,942 B | 1,251 B |
| Fixed policy | 243,082 B | 243,715 B | 1,251 B |
| Fixed policy with per-round Miller reductions | 242,482 B | 243,115 B | 1,251 B |

The independent `snarkjs` check uses the original four public signals and the approved VK. The standalone Script controls verify the same proof under each layout, then change one dynamic limb and check rejection. A separate lock changes one fixed policy limb and receives the genuine original proof and its correct dynamic values. The full companion is rebuilt using the pinned upstream Forth and linker, with one Forth call changed to assemble the two runtime limbs. The baseline must reproduce the approved companion byte for byte. [Pinned upstream companion](https://github.com/linzhm/4thGraph/blob/2a446174146e424d3b3153c06b69f2e7b14a3299/projects/spv-token/acceptance/token-proof-companion.fth) · [Shadow packet code](view-packet.fth)

Both pinned chain-gang and BSV Node 1.2.3 accepted all three layouts and rejected the changed dynamic and fixed limbs. Over five local standalone replays the chain-gang medians were 51.19, 42.41, and 45.32 ms in table order. The median Node RPC times were 135.27, 132.72, and 131.64 ms. The development evaluator measured a combined peak stack payload of 35,866 B for the baseline and fixed-policy layouts and 57,812 B for per-round Miller reductions. All peaked at 610 items. Fixing the policy alone saves 39,227 B while keeping the baseline's measured stack payload. The last 600 B require the higher measured peak.

The optional fresh-payment case independently funds the smallest companion lock in a synthetic replay, creates a fresh Groth16 proof for the new outpoint and spends it with a Coloroot output and an ordinary P2PKH fee input. One run measured a 243,285 B preparation and a 293,352 B settlement with the parent pushed literally. Witness generation, proving, independent verification and proof packet assembly took 17.70 seconds. Both engines passed the fresh spend. The archived proof issued for the earlier view failed at the verifier input while the holder and sponsor inputs passed in the independent node. The replay uses test keys and measures Script execution on complete inputs. Production admission, mining, and cold receipt proving are separate measurements.

Applying the existing parent and output reconstruction to that same signed spend reduced settlement to 117,578 B (360,863 B with verifier preparation). The bounded parent reconstruction produced 133,504 B (376,789 B with preparation). Both engines accepted every input of both variants. A changed reconstructed parent failed at the holder input while the sponsor and verifier inputs passed in the node. [Existing opening benchmark](../cr05-performance/README.md#复现)

## Reproduce

Use the approved test setup, tool configuration, and proof directory from the [CR05 fresh verifier replay](../../acceptance/README.md#cr05-fresh-verifier-control). Set `CR05_PROOF_DIR` to the directory containing that payment's `proof.json` and `public.json`. `CR05_SETUP_SHA256` is the independently approved SHA-256 of the setup's `build.json`. The comparison creates `CR05_SHADOW_OUTPUT` and writes its measured report and generated scripts there.

```sh
export PYTHONPATH=src:.:projects/coloroot/acceptance/replay
bash tools/verify_node.sh --profile long-script -- \
  python projects/coloroot/experiments/groth16-fixed-policy/replay.py \
  --setup "$CR05_TEST_SETUP" --approved-setup-sha256 "$CR05_SETUP_SHA256" \
  --proof-tools "$CR05_PROOF_TOOLS" --proof "$CR05_PROOF_DIR/proof.json" \
  --public-signals "$CR05_PROOF_DIR/public.json" --output "$CR05_SHADOW_OUTPUT" \
  --node --fresh-payment
```

The existing `Build.prove` generates and independently verifies the optional fresh proof. Its duration appears in the report. Omitting `--fresh-payment` runs the byte comparison and Script controls without issuing a new proof.

To compose the new lock with the existing parent and output reconstruction, pass `"$CR05_SHADOW_OUTPUT/fixed-policy-per-round/settlement.json"` to `benchmark_openings.py` using its documented Charter checkout and Node options.
