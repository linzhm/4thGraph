# RISC Zero 3.1.0 succinct receipt

[简体中文](spec.zh-CN.md) · [Project](../README.md) · [Issue #446](https://github.com/linzhm/4thGraph/issues/446)

## Pinned proof and statement

The host verifier accepts the RISC Zero 3.1.0 `InnerReceipt::Succinct` variant and the `poseidon2` suite. Supply the official `r0vm --receipt` encoding, a complete bincode 1.3.3 fixed-integer little-endian `Receipt` without trailing bytes. The fixture adapter caps the file at 512 KiB and the expected journal at 64 bytes. It takes a 32-byte image ID and the exact raw journal as separate hex arguments. The verifier context starts empty and installs only the Poseidon2 suite and the pinned succinct parameters, with development mode disabled. [RISC Zero verifier](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkvm/src/receipt/succinct.rs) · [Official receipt writer](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/r0vm/src/lib.rs)

| Parameter | Value |
| --- | --- |
| Prover and verifier source | `22c5fb90522cb4d9427d4af6c05e747d20be2b7f` |
| Crate versions | `risc0-zkvm 3.1.0`, `risc0-zkp 3.0.6`, `risc0-circuit-recursion 4.1.0` |
| Proof and circuit IDs | `RISC0_STARK:v1__`, `RECURSION:rev1v1` |
| Verifier parameters SHA-256 digest | `f57f355f816d73b9c94cf5c63baa6c70a45fff10cfe3f298a9c2508dc4a06ae8` |
| Approved control root and expected inner root | `e6feef13db7aed4a731c7b0852de1f5c89b137726073f625d05333184d3a551d` |
| Field and PCS | BabyBear `p = 2013265921`, degree-four extension `X^4 + 11`, FRI rate 1/4, 16-way folds with a final-degree threshold of 256, 50 queries |
| Commitments and Fiat–Shamir | RISC Zero Poseidon2 over BabyBear, 24 state cells, 16 rate cells, 8 output cells, 8 full rounds, 21 partial rounds. The verifier commits to the proof and circuit IDs and then the encoded globals and trace-size word before the trace commitments. |

[Locked dependency set](../reference/host/Cargo.lock) · [STARK parameters](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/lib.rs) · [Transcript verifier](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/verify/mod.rs) · [Hash suite](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/core/hash/poseidon2/mod.rs)

The neutral RV32IM guest, packed with the RISC Zero v1 compatibility kernel, has image ID `b5620171e6b25c980f7c8abec8237256c3f60f171cd3b376485890fadcf8832d`. It reads one little-endian u32. Input 0 writes the four ASCII bytes `demo` and input 1 writes `test`. In both cases the guest halts successfully. The two archived receipts were freshly generated with the official v3.1.0 prover. [Guest source](../reference/guest.S) · [Fixture hashes and inputs](../versions/v0.1.0/statements.json) · [Official release](https://github.com/risc0/risc0/releases/tag/v3.1.0)

The authenticated statement is `ReceiptClaim::ok(image_id, SHA256(journal))`. The claim commits to the ordered fields `input, pre, post, output, sys_exit, user_exit`. The input digest is all zeros, the pre-state digest is the image ID, and the post-state is `SystemState(pc=0, merkle_root=zero)`. The output has the journal digest followed by the zero assumptions digest. Both exit words are zero. For each tagged struct, hash the SHA-256 of its UTF-8 tag, the ordered 32-byte child digests, the little-endian u32 data words, and the number of child digests as a little-endian u16. [Receipt claim source](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkvm/src/claim/receipt.rs) · [Tagged struct encoding](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/binfmt/src/hash.rs)

## Script boundary

Build [claim.fth](../claim.fth) with the `check-claim-output` entry and the image ID and SHA-256 of the expected journal as byte bindings. The unlock pushes the raw journal first, followed by the first 128 bytes of the STARK seal. The first 64 bytes encode the pinned control root as eight canonical Montgomery u32 words alternating with zero padding words. The next 64 bytes encode 16 unsigned little-endian digest halves as canonical Montgomery u32 words. Script checks the bound journal hash, computes the SHA-256 Output and ReceiptClaim digests, and maps each digest half `x` to `x·2^32 mod p` before comparing the result to the raw bytes. Each word uses little-endian encoding. Script compares the raw prefix, including the zero padding.

The compiled slice checks the relation between the selected statement and those 128 bytes. Its weakest assumption is that another verifier authenticates the same bytes as globals from the verified STARK seal. Taken alone, the Script provides no proof soundness. The host verifies the Poseidon2 transcript, Merkle openings and recursion program control inclusion, the AIR constraints, and FRI. Host assurance relies on the pinned implementation and control root, the Poseidon2 and STARK soundness assumptions, and SHA-256 for the receipt claim. Upstream describes a conjectured 97-bit STARK security target. [Upstream security parameters](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/lib.rs)

The next Script step is to match one Poseidon2 permutation and the initial transcript commitment over the 32 globals plus the trace-size word against the upstream verifier. That gives a checked entry into the later control inclusion, recursion AIR, openings and FRI work. The current assembly entry is 4thGraph ScriptBuilder. A future spend package uses project-contract ABI v1. [Project contract interface](../../../docs/project-contracts.md)

## Reproduce

From the repository root, build the host reference and replay both archived receipts through the regular 4thGraph compiler. Add `--native` to the replay command with the pinned local chain-gang dependency installed from [tools/requirements-chronicle.txt](../../../tools/requirements-chronicle.txt).

```sh
project=projects/risc0-succinct-receipt
out=workspace/risc0-446
cargo build --locked --jobs 2 --manifest-path "$project/reference/host/Cargo.toml" --target-dir "$out/target"
PYTHONPATH=src:. python3 "$project/reference/replay.py" \
  --binary "$out/target/debug/fourthgraph-risc0-receipt" --check
```

To compile the `demo` statement on its own, run the following.

```sh
PYTHONPATH=src:. python3 -m fourthgraph.cli build "$project/claim.fth" \
  --kind script-builder --entry check-claim-output \
  --bind-bytes image-id=b5620171e6b25c980f7c8abec8237256c3f60f171cd3b376485890fadcf8832d \
  --bind-bytes journal-sha256="$(python3 -c 'from hashlib import sha256; print(sha256(b"demo").hexdigest())')"
```

For proving on Apple Silicon, extract `r0vm` from the pinned official asset into `$out`, checking the SHA-256 in the fixture manifest. These commands rebuild the checked-in guest ELF using the cached Rust toolchains and run two bounded local proving jobs in sequence. Each receipt includes random proof data. Compare the verified statements and Script measurements across proving runs.

```sh
rustc +nightly-2026-03-30 --target=riscv32im-unknown-none-elf --crate-type=lib \
  --emit=obj -C relocation-model=static "$project/reference/assemble.rs" -o "$out/guest.o"
"$(rustc +1.94.1 --print sysroot)/lib/rustlib/aarch64-apple-darwin/bin/rust-lld" \
  -flavor gnu -m elf32lriscv -Ttext=0x11000 --no-relax --strip-all "$out/guest.o" -o "$out/guest.elf"
cmp "$out/guest.elf" "$project/versions/v0.1.0/guest.elf"
host="$out/target/debug/fourthgraph-risc0-receipt"
image_id=$("$host" pack-guest "$out/guest.elf" "$out/guest.bin")
"$out/r0vm" --version
"$out/r0vm" --elf "$out/guest.bin" --id
printf '\000\000\000\000' > "$out/demo.input"
printf '\001\000\000\000' > "$out/test.input"
for name in demo test; do
  env -u RISC0_DEV_MODE RAYON_NUM_THREADS=2 timeout 100 "$out/r0vm" \
    --elf "$out/guest.bin" --hashfn poseidon2 --receipt-kind succinct \
    --initial-input "$out/$name.input" --receipt "$out/$name.receipt"
  journal=$(python3 -c 'import sys; print(sys.argv[1].encode().hex())' "$name")
  "$host" verify "$out/$name.receipt" "$image_id" "$journal"
done
```

Both proofs were generated in about 35 seconds each. Each 223,234-byte receipt contains a 222,668-byte seal. The compiled claim-output lock is 738 bytes and its framed witness is 135 bytes. The synthetic spend serializes to 196 bytes, or 996 bytes together with the parent. Peak development-evaluator stack use is five main-stack items, zero alternate-stack items, and 234 payload bytes. The captured replay records two host acceptances, two full-input chain-gang acceptances and the corresponding rejection cases. Node acceptance and WASM assembly are unverified. [Replay evidence](../versions/v0.1.0/measurements.json)
