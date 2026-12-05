# Demo-70 statement proof

This is the first #228 proof slice, based on the frozen Demo-70 fixture in #235. The existing launcher runs unchanged. The proof builder consumes its offline wire transactions and accepted input Script receipts. It matches the declared roles to the actual ordered prevouts and outputs before generating a circuit context. The same circuit and test key cover all 18 selected outputs across the 11 main transactions and the no-change alternate.

The four public inputs are the upper and lower 128-bit limbs of the policy hash and the selected-output receipt hash, in the existing order. The receipt uses the pinned domain, display-order payment txid, big-endian vout and SHA-256 of the serialized selected output. In the circuit, a one-hot witness selects the exact opening and flow for one fixture row. The circuit recomputes the receipt SHA-256 and checks consumed issuance rights, issued rights of 30 and 40, conservation across holder actions, and explicit burn amounts. The builder uses the same accounting relation for the two pre-merge transfers, the actual merge, the onward payment and both burns.

The verification key commits to this complete deterministic fixture context, including the actual offline transaction IDs. The verifier recompiles the expected public limbs from the payment and requested output. The statement can be checked with the locally selected test key. The build establishes fixture membership and accounting. Generalized parent authentication, proof-enforcing Script, trusted parameters and recursive verification or renewal are separate gates. Issuance-right and burn-receipt selectors exercise accounting; recipient credit continues to use token outputs.

## Reproduce

Use the same Python environment and clean pinned 4thGraph checkout documented for the [acceptance launcher](../acceptance/README.md). Install Circom and snarkjs outside the worktree. With the tools and the prepared phase-one file already present, the entire build runs offline.

```sh
npm install --prefix "$TOOLS" circom2@0.2.23 snarkjs@0.7.6

python projects/spv-token/proofs/build_demo70_statement.py \
  --toolchain "$FOURTHGRAPH" \
  --circom "$TOOLS/node_modules/.bin/circom2" \
  --snarkjs "$TOOLS/node_modules/.bin/snarkjs" \
  --ptau "$PARAMETERS/pot23_final_16.ptau" \
  --ptau-sha256 64085232624af7faf4c5dc7dd0e02ba161c0be74ee1763106c2dca230c5d42dd \
  --output "$REPORT"
```

Omit the last two parameter arguments for a compile-only run. It writes the generated context, complete build digests and measured dimensions to `statement-report.json`. With parameters, the same report adds witness, proof and transaction byte counts, proving and independent verification time, and the actual domain read from the proving key. The report retains the separate input Script receipt filenames. Two inert controls exercise a different selected row and a sibling output’s public inputs. Compilation for the frozen context gives 56,348 constraints, 55,845 wires, four public inputs and a 65,536-point Groth16 domain.

The example phase-one file is the truncated BLS12-381 Cardano PPOT artifact published at the source below. The build checks its file digest. Phase two uses the initial snarkjs setup without a circuit-specific contribution. Every generated key and proof is for offline testing only. [Published parameter files](https://github.com/p0tion-tools/cardano-ppot#prepared-and-truncated-files)

## Verify independently

Choose `VK_SHA256` from your local test configuration. The verifier checks that pin before loading the key and ignores any supplied public-input file. This command uses a separately selected exact R1 outpoint and recomputes all four public inputs from the raw payment. The independent pairing implementation is the existing repository Python verifier.

```sh
python projects/spv-token/proofs/build_demo70_statement.py verify \
  --toolchain "$FOURTHGRAPH" \
  --vk "$REPORT/demo70.TEST-ONLY.vk.json" --vk-sha256 "$VK_SHA256" \
  --proof "$REPORT/statements/merge.0/proof.json" \
  --request "$REPORT/replay/demo-merge.input.json" \
  --outpoint e84f08d447e13e08ad169cba61423491d316c7637c81511c3a8d83cc29e97a72:0
```

For R2, use `statements/transfer.0/proof.json`, `replay/demo-transfer.input.json` and outpoint `d2ed01d487ebf7e463c241e16e24815fcbc120f3fdb4af6d17c5e7ae4121f2ba:0`. Verification returns the statement verdict. Input Script, chain status and renewal retain their separate verdicts.
