# Single-token BLS12-381 regtest

The experimental shared-template `1→1` path uses a BLS12-381 Groth16 proof to open the direct parent and ties the declared token outpoint and quantity to the actual transaction. Script checks the holder signature, the actual verifier funding outpoint, and the complete ordered outputs. The recipient validates the payment, direct parents, and block inclusion locally.

The two recorded transfers used a test issuance anchor and a fresh circuit-specific `2^22` key. The second holder spent the first payment's `txid:1`. Both payments were mined by BSV Node 1.2.3 and independently replayed after node shutdown. Each complete bundle comprises companion funding, verifier funding, and settlement.

| Measurement | Each transfer |
| --- | ---: |
| Companion funding | 1,454 B |
| Verifier funding | 256,771 B |
| Settlement | 139,746 B |
| Total | 397,971 B |
| Change between generations | 0 B |

The measured Python/Metal proving times were 146.59 and 149.42 seconds. The circuit has 3,788,519 constraints. The parameter transcript, verification key, actual transactions, node results, negative cases, and timings are in [the recorded fixture](../fixtures/closed-single-v014-cofactor-regtest/summary.json). The verification material is for an isolated test, and the setup contribution and issuance keys do not represent production ceremonies or authorities. The regtest covers two consecutive `1→1` transfers under one policy. Broader MIMO, lifecycle and bridge acceptance remain separate work.

The verifier compiler is 4thGraph at commit `71774e95baa6e42ae1b83c89cc8646a34146c6bc`, using `projective-cofactor` and Chronicle. The receiver needs that clean checkout, the pinned verification key, the adopted block headers and the receipt packets. Run from the repository root with chain-gang, `wgpu==0.33.0`, `py-arkworks-bls12381==0.5.0`, and `ecdsa` installed.

```sh
export PYTHONPATH=.:projects/spv-token:projects/spv-token/recursion:projects/spv-token/reference:projects/groth16/reference
fixture=projects/spv-token/fixtures/closed-single-v014-cofactor-regtest
python projects/spv-token/recursion/run_closed_single.py --replay \
  --fourthgraph "$FOURTHGRAPH_V014" --out "$fixture" --pins "$fixture/recipient.json"
```

Fresh proving additionally requires the matching circuit `.r1cs` and `.sym`, the verified snarkjs `.zkey` whose SHA-256 is recorded in the fixture, and the matching Metal NTT shader. These large artifacts are provisioned separately. The main entry point accepts `--emit --shared-template --fourthgraph "$FOURTHGRAPH_V014" --verifier-layout projective-cofactor` to generate the Circom source. Compile with `--prime bls12381 --O1 --r1cs --sym`. Run the fresh regtest with `--shared-template --template-codec insert --fourthgraph "$FOURTHGRAPH_V014" --verifier-layout projective-cofactor --payments 2` and matching `--build`, `--zkey`, `--verified-zkey-sha256`, `--ntt-shader`, `--node-url`, and `--cookie` arguments. Use test-only keys and an isolated Chronicle-enabled node.

When supplied, the verified key fingerprint is checked before the output directory is created or the regtest node is contacted.
