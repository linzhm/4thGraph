# Demo-70 payment output binding

This experiment binds a signed managed Demo-70 payment's exact transaction ID, selected vout and serialized output to the verifier input's ForkID ALL digest. It parses the complete legacy transaction in the RISC Zero guest and exposes the token and verifier outpoints. The public statement also carries the requested policy hash, verifier amount and scriptCode hash so the verifier can compare them with its local configuration.

The sample is the 18-unit first payment mined on isolated regtest at height 107. The actual signed transaction is 289,310 bytes, including the 283,115-byte verifier funding transaction carried in the first input's unlocking script. Bitcoin's double SHA-256 of the payment uses 4,522 compression blocks. The sample also has a distinct 12-unit change output. Their vouts and output digests differ, while their transaction ID and ForkID ALL digest agree. The fixture generator computes the expected values using the existing Python transaction and managed policy code and checks them against the recorded proof statement and selected block opening.

The scope of this proof is the wire-to-spend-statement binding. The full application receipt still needs to verify the predecessor proof against the authenticated token input and verify the required transaction rules. Inclusion and tip-scoped spend status require separately selected chain evidence. [Cold-wallet receipt #228](https://github.com/linzhm/4thGraph/issues/228)

## Build and run

Use the RISC Zero `r0.1.97.0` Rust toolchain for the guest and native Linux Rust with a C++ compiler for the host. The Linux x86-64 guest-toolchain archive used here has SHA-256 `100b597d605b706bec94e1d32bfaaf5851df8d75173f986d4b56a3e90916be53`. [RISC Zero toolchain release](https://github.com/risc0/rust/releases/tag/r0.1.97.0)

The host builds with the CPU prover and development receipts disabled. Generate the input with the actual budgeted node replay and operator material described in the [managed Demo-70 guide](../../docs/demo70-management.md). Select the checkpoint from the validating node independently of the receipt sender.

```sh
python projects/spv-token/proofs/payment_binding/prepare.py \
  --policy "$PAYMENT_POLICY" --request "$SPEND_REQUEST" --material "$OPERATOR_MATERIAL" \
  --receipt "$MINTED_PAYMENT_RECEIPT" --checkpoint "$PAYMENT_CHECKPOINT" --vout 0 --output "$FIXTURE"

cd projects/spv-token/proofs/payment_binding
RUSTC="$RISC0_TOOLCHAIN/bin/rustc" \
  RUSTFLAGS='-C passes=lower-atomic -C link-arg=-Ttext=0x00200800 -C link-arg=--fatal-warnings -C panic=abort --cfg getrandom_backend="custom"' \
  "$RISC0_TOOLCHAIN/bin/cargo" build --locked --release --target riscv32im-risc0-zkvm-elf --bin payment-guest
cargo build --locked --release --features prove --bin payment-binding

target/release/payment-binding execute target/riscv32im-risc0-zkvm-elf/release/payment-guest \
  "$FIXTURE/payment.wire" "$FIXTURE/parameters.json" "$FIXTURE/expected.json"
target/release/payment-binding prove target/riscv32im-risc0-zkvm-elf/release/payment-guest \
  "$FIXTURE/payment.wire" "$FIXTURE/parameters.json" "$FIXTURE/expected.json" "$RECEIPT"
target/release/payment-binding verify "$APPROVED_GUEST_IMAGE_ID" "$EXPECTED_PAYMENT" "$RECEIPT"
```

The recipient pins the program image ID from its own approved build and checks every field of the expected payment statement. Verification of a serialized receipt uses the pinned image ID and expected statement. Build with `--features host` for the verification-only executable.

## Measured run

Each output check used 404,241 user cycles in one segment with a `2^20` cycle limit. Guest execution took 47–50 ms on the test machine. Creating the 225,058-byte succinct receipt for the 18-unit output took 341.1 seconds on four CPUs. An independent verifier with the locally pinned guest image and expected statement verified the serialized receipt with the signed transaction absent. It rejected the same proof against the change output or a different image ID. The guest also rejected a transaction with changed unlocking bytes against the original expected statement, even though the changed bytes preserved the ForkID ALL digest.
