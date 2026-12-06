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
