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

## One VK for independently built mints

The fixture circuit above compiles each row’s opening, including the display-order payment txid, along with its selected slot, output hash and accounting totals. The mint circuit derives its constants solely from the same policy, the issuer and token holder locks, both rights and token amounts, and the supported transaction encoding. The signed genesis and mint transactions enter as private wire-byte witnesses.

For each proof, the circuit recomputes both transaction IDs, ties the mint input to the exact genesis prevout, and constrains that slot to its corresponding issuer right and serialized token output. It computes the existing receipt hash for the signed mint and vout 0. The independent recipient verifier recomputes the same four public inputs from the raw mint and uses a locally pinned test VK. The two instances use different synthetic bootstrap anchors, consume different rights, and issue 30 and 40 units. The builder compiles once and generates one test key before either signed instance is built.

This experiment covers the canonical fixed-width one-input genesis and mint shapes, with 72-byte scriptSigs and pinned output roles. The native 4thGraph Script receipts independently validate the issuer signatures. The mint statement leaves genesis ancestry, chain inclusion, unspent status, proof-enforcing Script, approved parameters and VK, and recursive proof renewal open.

```sh
python projects/spv-token/proofs/build_demo70_mint.py \
  --toolchain "$FOURTHGRAPH" \
  --circom "$TOOLS/node_modules/.bin/circom2" \
  --snarkjs "$TOOLS/node_modules/.bin/snarkjs" \
  --ptau "$PARAMETERS/pot23_final_19.ptau" \
  --ptau-sha256 00265eab7bf0872de844e65199f985ce54caeebd292a7ac68d574264d08d12ad \
  --output "$MINT_REPORT"
```

Use the pinned Cardano phase-one file and the same snarkjs 0.7.6 environment. The build uses an initial test-only phase-two key. `mint-report.json` records both exact prevouts and receipt outpoints, the actual proving domain, independent verdicts, and the VK identity. The controls exchange the already signed instances’ public inputs and supply the other genuine parent as witness data. Both controls must reject. [Published phase-one files](https://github.com/p0tion-tools/cardano-ppot#prepared-and-truncated-files)

## Spend the received R1 output

The transfer slice receives and verifies the exact 40-unit merge output from the original fixture, saves it in R1's local store, then reopens that record to build and sign the ordinary transfer. The primary payment has one token input and one ordinary BSV fee input, then pays 39 units to R2 and returns 1 to R1. The separate no-change control spends the same restored token coin with one total input and exercises native authorization offline.

The transfer circuit checks the fixed signed wire shape and both serialized output roles. It recomputes the signed payment txid from the complete wire witness, including the exact token and fee prevouts, input order and unlocking scripts. The original four limbs still bind the policy and selected output. R2 separately resolves vin 0 against the actual received parent transaction, checks its R1 locking bytes and amount, and independently replays both native authorizations. Parent existence and confirmed unspent status are outside this offline test's scope.

The existing #226 adapter verifies the new ordinary proof and the earlier merge credential as distinct handoffs using locally pinned test VKs for their respective actions. The prior proof is the fixed-fixture statement from the earlier build. R2 checks that credential against the same output actually spent by the transfer. Recursive verification of the predecessor within the transfer proof and an approved Script verifier package remain open. The missing-credential control requires the ordinary statement to verify while the overall test receive gate stays blocked.

```sh
python projects/spv-token/proofs/build_demo70_transfer.py \
  --toolchain "$FOURTHGRAPH" --detached-toolchain "$DETACHED_RECEIPT_CHECKOUT" \
  --circom "$TOOLS/node_modules/.bin/circom2" --snarkjs "$TOOLS/node_modules/.bin/snarkjs" \
  --ptau "$PARAMETERS/pot23_final_19.ptau" \
  --ptau-sha256 00265eab7bf0872de844e65199f985ce54caeebd292a7ac68d574264d08d12ad \
  --predecessor-vk "$REPORT/demo70.TEST-ONLY.vk.json" \
  --predecessor-vk-sha256 0193c9de38b6acc22b31cd934afe246633ff3938c04d2bb12c729549dedb6287 \
  --predecessor-proof "$REPORT/statements/merge.0/proof.json" \
  --output "$TRANSFER_REPORT"
```

Set `DETACHED_RECEIPT_CHECKOUT` to a clean checkout of merged `dev@2c831ea869b9910e8e638273d45167a072554b15` as pinned in the [acceptance instructions](../acceptance/README.md#isolated-recipients-and-regtest). The preceding statement build is `$REPORT` from the first recipe above. The transfer generates its own initial test-only key. The builder runs the cold verification below in separate processes for the complete and missing-predecessor inboxes.

```sh
python projects/spv-token/proofs/build_demo70_transfer.py receive \
  --toolchain "$FOURTHGRAPH" --detached-toolchain "$DETACHED_RECEIPT_CHECKOUT" \
  --inbox "$TRANSFER_REPORT/inbox" --local-config "$TRANSFER_REPORT/r2.local-test.json" \
  --output "$TRANSFER_REPORT/r2-independent"
```

Select both test VK pins and the expected outpoints from local configuration independently of the inbox. When moving the report, update the local VK paths to where you installed the two keys. The cold verifier exits 2 on an unfulfilled receive gate and still writes the separate verdicts.
