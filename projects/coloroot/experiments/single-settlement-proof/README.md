# Coloroot single-settlement-proof reference

This executable experiment specifies **synthetic relation behavior**. The
reference frame is a public encoding with no cryptographic seal. The test
history replays exact parents and stands in for recursive verification. The
colored scripts are deliberately unspendable. No prover, wallet, Script
engine or node is used.

## Run

From the repository root:

```sh
PYTHONPATH=src python3 -B projects/coloroot/experiments/single-settlement-proof/replay_reference.py
PYTHONPATH=src python3 -B -m unittest discover -s projects/coloroot/experiments/single-settlement-proof -v
```

The demo runs the approved synthetic issuance anchor, 1→1, 1→2, separate
successors of both outputs, a merge with two different parents, and a
seven-input, seven-output transition with a supplemental batch. In this
experiment six is a witness grouping size. The extra batch must cover the
actual seventh input. The ordinary P2PKH sources pay satoshi fees and add
zero colored units. This experiment does not assert the live Coloroot
supplemental-output encoding.

## The binding

- A transfer resolves every input from exact parent transaction bytes. A
  colored input must open the actual parent `txid:vout` and refer to an
  accepted parent statement. The issuance case instead pins one exact anchor
  and a fixed supply. The child frame binds the ordered colored inputs and
  their accepted parent statements.
- The common view consists of version, `hashPrevouts`, `hashSequence`,
  `hashOutputs` and locktime. The reference cross-checks these against the
  existing `SIGHASH_ALL | FORKID` preimage constructor for every modeled
  colored or anchor input. The input-local outpoint, script code, amount and
  sequence belong to the individual input preimage. The reference resolves
  them from parent data and does no signature authentication.
- Exactly one frame is installed in the selected token or anchor input's
  unlocking bytes. The public frame excludes the current final txid and
  does not appear in the output hash. Once the final transaction exists,
  each receiver extracts its selected output and the same frame from that
  original transaction. The extractor checks the expected final txid, vout,
  profile and shared fields independently of the other receiver's index.
  A cold verifier would still need the real seal, approved verifier
  configuration and a separate inclusion decision.
- Deployment also needs a Script rule that makes successful verification
  by the proof carrier mandatory for the whole transaction. Other token
  inputs cannot use their ForkID preimages to read the carrier's unlock.
  The reference's local check of all input scripts provides no evidence
  that the existing covenant enforces that rule on chain.

## Feasibility and missing evidence

The two requested v0.1.4 source records and the matching raw settlement
baseline were unavailable to this experiment. Published maintainer reports
describe separate Groth16 settlement and RISC Zero lineage artifacts. They
do not supply a matched one-proof baseline here.
[Coloroot tracking issue](https://github.com/linzhm/4thGraph/issues/247)

RISC Zero documents composition and a BN254 Groth16 outer compression path.
The public 4thGraph BN254 example instead precomputes its five-input MSM for
a fixed statement. Recompiling that lock for every payment does not
demonstrate one verifier for changing settlement statements. The published
BLS12-381 fixture uses a different curve and verifier and cannot validate a
BN254 seal as-is.
[RISC Zero recursion](https://github.com/risc0/risc0/blob/main/website/api/recursion.md)
[4thGraph BN254 verifier](https://github.com/linzhm/4thGraph/tree/c45333dda8d242fdd69939f03e67e402cd65fc4e/projects/groth16-bn254)
[4thGraph BLS12-381 fixture](https://github.com/linzhm/4thGraph/blob/c45333dda8d242fdd69939f03e67e402cd65fc4e/projects/groth16-bls12-381/docs/four-input-v1.md)

In the RISC Zero v3.0.6 source, `composite_to_succinct` rejects Groth16
assumptions and the native `resolve` function accepts succinct STARK
receipts. The Coloroot crate pin could not be checked. This upstream
version cannot directly use a published Groth16 seal as an assumption in
that compression path. A candidate that verifies parent BN254 seals in
the guest would need its own pinned verifier and acceptance run. Its
cost and compatibility are unmeasured.
[RISC Zero composition](https://dev.risczero.com/api/zkvm/composition)
[RISC Zero v3.0.6 prover source](https://raw.githubusercontent.com/risc0/risc0/v3.0.6/risc0/zkvm/src/host/server/prove/mod.rs)

A real prototype needs the exact approved VK, public-signal codec and a
verifier that accepts varying statements. It must also demonstrate that the
same published parent seals can feed one- and two-parent continuation,
without unpublished parent receipt bytes. The reference records real SNARK,
regtest Script and cold-wallet proof as `not_run`. Transaction-size savings
remain `not_measured` until both versions of the same shape, with the same
actual certified inputs and outputs, are available.

For the first real verification, require two different authenticated
statements to pass under the same byte-identical lock and VK. Then spend one
published parent seal and two independently published parent seals using only
those seals and their original transactions as parent evidence. Cost
comparison requires a pre-existing raw transaction for each same-shape
baseline, the final raw transaction and any setup transactions. Record
on-chain bytes and optional wallet material separately.
