# RISC Zero provenance toolchain

The local prover uses RISC Zero 3.1.0 and the SPV Token `checkpoint-image` and `checkpoint-verify` binaries at commit `11c919ab9f87de22ddbbb94bf701f61f6ab2d874`. The verifier checks the cryptographic receipt against an image ID and a 32-byte journal digest supplied by the verifier's caller. Keep the approved image ID in local policy. Review a build's new image ID before approving it.

On Linux x86-64 the tested toolchain uses host Rust 1.97.0, guest Rust `r0.1.97.0`, and `r0vm` from `cargo-risczero` 3.1.0. The release artifacts and SHA-256 digests are below.

| Release artifact | SHA-256 |
| --- | --- |
| `cargo-risczero-x86_64-unknown-linux-gnu.tgz` | `415ca205d4408f5d768b9e4d623f2aac6b869329a6cf965f0c57a88a6dbb5871` |
| `rust-toolchain-x86_64-unknown-linux-gnu.tar.gz` | `100b597d605b706bec94e1d32bfaaf5851df8d75173f986d4b56a3e90916be53` |

[RISC Zero release](https://github.com/risc0/risc0/releases/tag/v3.1.0) · [Guest Rust release](https://github.com/risc0/rust/releases/tag/r0.1.97.0)

Build the upstream host tools with host Rust on `PATH`. Set `SPV_REPO` to a checkout containing the pinned revision and `CR_RISC0_BUILD` to an absolute build directory. Extract the two release archives into that directory as `r0vm/` and `guest-rust/`.

```sh
rev=11c919ab9f87de22ddbbb94bf701f61f6ab2d874
bench=projects/spv-token/recursion/parentbinding/risczero/benchmark
mkdir -p "$CR_RISC0_BUILD/upstream"
git -C "$SPV_REPO" archive "$rev" "$bench" | tar -x -C "$CR_RISC0_BUILD/upstream"
CARGO_TARGET_DIR="$CR_RISC0_BUILD/host-target" cargo build --locked --release \
  --manifest-path "$CR_RISC0_BUILD/upstream/$bench/Cargo.toml" \
  --bin checkpoint-image --bin checkpoint-verify
```

`lineage_risc0.Risc0Toolchain` accepts the absolute paths of host `cargo` and `rustc`, guest `rustc`, `r0vm`, and the two host tools, in that order. `build_guest` builds the locked Rust guest and returns the image and computed image ID. `prove_receipt` accepts the encoded private witness frame as bytes.

The build and prove commands read a toolchain JSON file with those paths under `cargo`, `rustc`, `guest_rustc`, `r0vm`, `checkpoint_image`, and `checkpoint_verify`. The journal file contains the 32 raw digest bytes produced by `lineage.py prepare`.

```sh
python3 projects/coloroot/acceptance/replay/lineage_risc0.py --toolchain tools.json build \
  --build-dir "$CR_RISC0_BUILD/colorroot-guest"
python3 projects/coloroot/acceptance/replay/lineage_risc0.py --toolchain tools.json prove \
  --image "$CR_RISC0_BUILD/colorroot-guest/image.bin" --approved-image-id "$CR_IMAGE_ID" \
  --witness witness.bin --journal journal.bin --receipt receipt.bin
```

The first published test image includes the absolute source paths emitted by the Rust toolchain. Builds from different directories may produce a different image ID. Verify archived receipts with the locally approved ID for their published image.

A recipient can construct `Risc0Verifier` with the `checkpoint-verify` binary alone. `verify_receipt` takes the receipt path and the locally approved image ID and expected journal digest as 32-byte values. Both proof entry points require native `succinct` receipts. The prover runs locally with RISC Zero development mode disabled.

## Renewal computation comparison

The renewal guest reads the exact transaction and compiled covenant into word-aligned buffers. RISC Zero SHA-256 can hash full blocks there without copying those fields. The guest hashes the shared covenant once per receipt and uses the already validated selected output to build the journal. The existing private witness format, complete transaction SHA256d, exact TxOut commitment, and verification of every actual colored predecessor still apply. Block inclusion can be checked after proving begins. [Receipt-first acceptance](../README.md#start-receipt-work-before-choosing-a-spend)

The comparison used the same witness, expected journal, and genuine predecessor receipts on each side. The split uses CR04 with one confirmed base receipt. The distinct-parent merge uses the [v0.1.3 CR03 profile](../../versions/v0.1.3/settlement-profile.json) with two independently proved predecessor receipts.

| Archive replay | Renewal user cycles before | After | Reduction | Segments at limit 19 |
| --- | ---: | ---: | ---: | ---: |
| CR04 split, 6,000 colored satoshis | 757,547 | 388,335 | 48.7% | 2 → 1 |
| CR03 distinct-parent merge, 10,000 colored satoshis | 608,885 | 362,632 | 40.4% | 2 → 2 |

At limit 20 both cases use one segment, and the actual padded cycles drop from 1,048,576 to 524,288. At limit 19 the split also drops from 1,048,576 to 524,288. The merge at limit 19 uses 557,056 padded cycles in the candidate. The host reports both `user_cycles` and `padded_cycles`. A complete proof also includes recursion and host cost. The earlier split produced and independently verified a 223,290 B receipt in 1,373.8 seconds at limit 20.

The same 6,000-satoshi CR04 outpoint completed a new proof in 520.7 seconds at limit 19, 62.1% less wall time in these two CPU runs. The candidate receipt is 223,290 B and independently verified under image `8735ba5a2a621e32eb54e6484d383bd205b19e260f1eee54233eafd3c1a2e3d2`. The receipt-first runner started the job with its chain view at height 106 and constructed both outgoing candidates afterward. It published the confirmed receipt after checking the incoming transaction's inclusion at height 107. The new journal binds the candidate image ID. This is a historical two-run observation, not an isolated wall-time benchmark of the guest change: the image and segment limit both changed. Use the matched limit-20 cycle counts above to compare guest execution. The archived timing also predates the current receipt-first runner’s pinned all-input verification; it is not an end-to-end latency measurement for that path.

Build the candidate with `build --renewal` as above. The [receipt-first runner](foundry_receipt_before_send.py) exports `witness.bin`, `journal.bin` and `assumptions.json`. To hold the journal and predecessor approval constant in execution tests, give both images the same three files and independently pin each ELF's actual image ID.

```sh
COLORROOT_SEGMENT_PO2=19 "$CR_RENEWAL_HOST" execute "$R0VM" "$CR_RENEWAL_ELF" \
  "$CR_FRAME/witness.bin" "$CR_FRAME/journal.bin" "$CR_RENEWAL_IMAGE_ID" - "$CR_FRAME/assumptions.json"
```

Use the candidate image ID in the wallet's new receipt profile and in the proof witness when generating a new receipt. A new image ID requires explicit local approval. Recursive predecessors are checked against the renewal image ID carried by the approved profile, so continuity across a change of renewal image needs its own acceptance. Archived image approvals and proofs remain usable for their original profiles.

## Wallet verification cost

The verifier now constructs the journal from the canonical TxOut after checking the adopted-chain inclusion. Foundry uses that same verified output for predecessor preparation. It still checks the locally approved verifier binary and performs native receipt verification for each proof. In 30 interleaved runs per variant with real CR04 issuance, split and merge receipts, median wallet CPU time for a fresh adapter and first validation fell from 11.15, 11.22 and 12.81 ms to 9.99, 10.33 and 11.18 ms, respectively. These intervals exclude the native verifier call. End-to-end times varied across the shared host samples.
