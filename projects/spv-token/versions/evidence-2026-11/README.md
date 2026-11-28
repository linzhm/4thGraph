# SPV Token reference evidence

[Project](../../README.md) · [Acceptance](../../docs/acceptance.en.md) · [Security](../../docs/security-model.en.md)

The current project is an experimental migration, not a released lifecycle. The historical D+A lifecycle and the newer Chronicle single-token experiment are separate policies and cannot be concatenated. The D+A `fee021bef3b013f25f949991f2410af0642d77cc` snapshot was reviewed locally, but no public, immutable import location for that exact snapshot has been established; its reported nine-action replay is historical evidence, not a reproducible fixture in this PR. Do not infer multi-batch or freeze coverage from the single-token fixture below.

## Public single-token fixture

PR [#148](https://github.com/linzhm/4thGraph/pull/148) contains the actual public test archive at immutable head `7112c52ccdc38f6530b02f66cdb0e220a50e0c37`. This PR does not duplicate the archive. From the repository root, import the pinned public files into ignored `projects/spv-token/workspace/` (network is needed only when the commit is not already present):

```sh
projects/spv-token/reference/import-fixture.sh
```

The importer reads files from that exact Git commit and checks all seven pinned SHA256 values before installation; in particular `packets.json.xz` is `12ddb7b0c1e443f90693c6ce2d3b40e92cfd22efbd824fcf09958e47b106009a`, the summary is `462734e7dd38c3a737a015b535f945e0f465c6fd4872937dade9af04f16390d8` and the CCTP-specific VK is `cc577fe717d6f62d8dffe42f23c7bd0036adc1e3109d07a69fd8f6cfabcaac6c`. An existing different directory fails closed. The original `71774e95baa6e42ae1b83c89cc8646a34146c6bc` verifier source hash and module hashes are pinned in [the link configuration](../../reference/groth16-link.json); its witness layout is projective-cofactor and era Chronicle. The archive reports 3,788,519 R1CS constraints; it is not the D+A circuit or VK.

The independent regression compares both real funding transactions and fixed payments against Forth-built holder, companion and full verifier locks. It separately constructs vin 1 and vin 2 from the archived structured public fields and compares the complete bytes, then validates both unchanged transactions and actual parents with pinned chain-gang. Vin 0, the proofs and signatures are still archive inputs. Install the pinned engine from the repository's `tools/requirements-chronicle.txt`; then run:

```sh
PYTHONPATH=src:. python3 -m unittest tests.test_spv_imported_fixture
```

In the reviewed local environment this passed for both transactions, including all three actual inputs, using chain-gang `0.13.2` at `74676b9c002c452e7f21a9ed9265f4972bef03f6`. The test checks the pinned revision before replay; engine success is a full-transaction verdict. No new proof, signature, node synchronization, current unspent check or broadcast is implied. If the fixture is absent the test explicitly skips, and no archive-dependent verification has run.

The archive's 1,024→796 B insertion result is an old-encoder oracle, not a Forth/WASM output. The full approximately 103 KB vin 0 encoding, three new unlockers in one replay, mint, multi-batch transfer, freeze/unfreeze, burn and release remain unimplemented or unaccepted in the new project. See the [acceptance matrix](../../docs/acceptance.en.md) and [security model](../../docs/security-model.en.md).

## Same-ancestor / SIGHASH_NONE boundary

`tests.test_spv_sighash_none_boundary` constructs an isolated transaction graph whose two branches spend different vouts of the same synthetic Genesis and whose outputs use the same Forth token-shaped lock. It verifies with the existing ForkID preimage implementation that `SIGHASH_NONE` leaves `hashOutputs` zero and unchanged when the fee branch's output changes, while `SIGHASH_ALL` changes. This is a transaction/sighash-layer check only. No new signing or broadcast occurs.

The crucial further test remains **skipped**: obtain an existing independently validated P2PKH `SIGHASH_NONE` signature fixture, then use an actual asset-creation validator to accept an authorized issuance vout and reject the ordinary-fee descendant for its creation role despite identical metadata. The synthetic test does not prove a valid signature or authenticate either output as a token. Missing proof, signature or a different lock must not be used as a substitute for the intended rejection. This is neither a node verdict nor a completed new-Forth provenance check.

## D+A historical proof: optional component check

A historical D+A `mint-300-proof.json` was locally tested against the newer Forth verifier with the D+A key and original proof, not the B single-token key. The historical fixture SHA256 was `416a8b9b3f490ee921d79f00fe24d6b7dc3f10ad251e56acc3a0029d8db094a3`; its recorded VK fingerprint is `82838b211d67c4a099b7e0f41cfbf30e689623038b92525576f64f5908d851af`. The public A fixture is not available in this PR. If an authorized copy and its `summary.json` are available, after importing the public B plan as above, run the independent pinned engine with:

```sh
PYTHONPATH=src:. python3 projects/spv-token/reference/check_lifecycle_groth16.py --fixture "$A_FIXTURE"
```

The checker verifies the archived key and constraint pins, original statement digest, two 128-bit input order, and unchanged Groth16 proof coordinates; it normalizes the equivalent curve label and recomputes the newer layout's auxiliary witness. Local chain-gang component evaluation passed and a changed input was rejected. This does not authenticate a real transaction, check chain activation height, produce a new proof, or establish an upgraded lifecycle. A's 13,787,986 constraints do not shrink to B's `2^22` circuit by replacing a verifier.

## Historical validator synthetic probe

The optional [legacy provenance probe](../../reference/check_legacy_provenance.py) uses the actual public `ConfirmedLineage.token`, `MintPolicy` and `Policy.state` from immutable #148 head `7112c52ccdc38f6530b02f66cdb0e220a50e0c37`. It constructs one isolated synthetic Genesis with issuance-state and ordinary P2PKH outputs. The legitimate branch consumes the issuance slot and creates a token; the ordinary branch consumes the other slot and produces an identical token lock and value. The same issuer/owner/asset/quantity and real synthetic outpoints are used. The ordinary branch's FORKID|NONE preimage does not commit to its output. A different independent sponsor funds the legitimate branch, avoiding a shared consumed outpoint.

The historical lineage entry accepts the synthetically well-formed issuance and rejects the ordinary branch specifically because its token output is not linked to an authorized administrative input. The historical lifecycle state classifier assigns an unbacked fee parent `kind=0, units=0`; this is a state-classification check, not proof that a P2PKH fee parent satisfies that lifecycle's full input shape. The loader assumes all supplied synthetic transactions are confirmed/consensus-valid. No signature, inclusion proof or node is verified; the profile is a synthetic fixed lock and the lifecycle VK is deliberately unused. An existing independently validated P2PKH NONE witness and full new-Forth asset-creation check remain required.

```sh
projects/spv-token/reference/import-legacy.sh
PYTHONPATH=projects/spv-token/workspace/legacy-reference:projects/spv-token/workspace/legacy-reference/projects/spv-token/reference:projects/spv-token/workspace/legacy-reference/projects/spv-token/recursion:projects/spv-token/workspace/legacy-reference/projects/groth16/reference python3 -m unittest tests.test_spv_legacy_provenance
```

The importer extracts public source from the fixed Git object into ignored workspace, not into the PR. It requires the legacy test dependencies, including `ecdsa`; no source-chain RPC, signature, new proof or broadcast is used. If the source is not imported, the test skips explicitly.
