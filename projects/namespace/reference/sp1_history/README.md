# SP1 compressed history for the native Lease

This backend depends on #487 at `e9f8a687c5a52a4bcf965f7ed89fbf2d9ee76c27` for the 100-byte public statement. The first 32 bytes bind the #487 domain, name, selected base, issuance and history depth. The remaining 68 bytes bind the exact spent outpoint and double-SHA-256 of the serialized Lease output. The selected view is synthetic. Claims about historical confirmation height, expiry and inclusion require independently authenticated evidence. [Namespace acceptance gate](https://github.com/linzhm/4thGraph/issues/486) · [Pinned statement](https://github.com/linzhm/4thGraph/pull/487)

## Native signed inputs

The fixture code uses the unchanged #487 Path, OPEN and SETTLE scripts and transaction bytes, with their pinned source digest and existing offline input replay. It prepares and signs UPDATE, TRANSFER and RENEW using the existing Lease constructor and public fixture controllers. Each Lease input and synthetic sponsor input runs under pinned Chain-gang 0.14.0. RENEW accepts with the existing owner witness and second payout output, and rejects if either is stripped. The RENEW history statement terminates at the signed TRANSFER. The subsequent statement terminates at the completed signed RENEW and can be used by a later spend. [Fixture input](native.py)

```sh
PYTHONPATH=src:projects/namespace/reference python3 projects/namespace/reference/sp1_history/native.py
PYTHONPATH=src:projects/namespace/reference python3 -m unittest sp1_history.test_history_binding -v
```

Use the existing Python environment with Chain-gang 0.14.0 at `a984c80ccdf40d7c33a3323725d22dec6f1c261f` and deterministic fixture signing support. Add `--wire` to export the exact synthetic source and signed transactions.

The two repeated signed wire exports matched at SHA-256 `7384b512184f28f6df974bc37f4e9b61d29317ecd5a9ff8f18c0e30f56c3aaf6`. The exact 100-byte RENEW history statement has SHA-256 `95407a2f4b974179915022c4232e6f718f565f6f0f01150c03d08aaa49b75c54`. The next history statement has SHA-256 `6aba486a89f66d415098d698012c2ea5f3bae8a6f060518b1d1a001f6e33488c`.

## Compressed proof binding

`sp1-namespace-native-statement` constructs the same statement from trusted context and the native Lease's authenticated ForkID ALL preimage and locking state. The real RENEW's preimage and state reproduce the signed TRANSFER endpoint. The call site must pass the same preimage to the native CHECKSIG binding and supply the actual locking state.

`sp1-namespace-bind-history` checks the committed SHA-256 of that statement, the expected guest key, the approved recursive-key root, the completion flag and zero exit status. It uses the SP1 v5.2.4 recursive field layout of 231 little-endian BabyBear elements. The recursion verifier must authenticate this same field vector under an approved CompressAir verifying key. [Forth words](../../forth/sp1-history-claim.fth) · [Recursive field order](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/crates/recursion/core/src/air/public_values.rs) · [SDK compressed verification](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/crates/prover/src/verify.rs#L304)

The #477 compiler reaches the Core transcript's zeta and local lookup sum. Native Compressed carries a CompressAir shard and recursion verifying key, with different public fields and chip constraints. The remaining Script gates are the recursive public-values Poseidon2 digest, verifying-key membership or an explicitly pinned allowed key, and the complete CompressAir AIR, PCS, FRI and Merkle checks. The history guest must authenticate the approved SETTLE and prove historical authorization and native successor rules from the signed transactions. The later #487 RISC Zero V8 result authenticates issuance through SETTLE on the host. Its shared Rust lineage walker binds exact native outpoints and txout hashes, with authorization from native Script. That receipt and walker provide source and comparison evidence for this lane. The SP1 guest still needs its own authenticated base and historical owner checks. [V8 source proof and Rust lineage](https://github.com/linzhm/4thGraph/blob/938ba76b7eec6b82c45f4c5a1c4f8d906aa2ae84/projects/namespace/docs/verification.en.md#v8-source-proof-and-unsigned-lease-replay) Native host replay supplies reproducible witness material for that guest. [Core comparison](https://github.com/linzhm/4thGraph/pull/477)

For the proof-required Lease variant, consume the proof witness before the existing Lease stack-depth check. Require successful proof verification for the statement constructed from the same state and candidate preimage consumed by the native owner, payout and successor rules. Current direct Lease successors copy the existing suffix. Previously created Lease outputs therefore require a compatible transition or a newly issued proof-required profile before they can enforce the verifier. A matching Namespace Compressed receipt, proof-required RENEW and real BSV Node acceptance remain pending.
