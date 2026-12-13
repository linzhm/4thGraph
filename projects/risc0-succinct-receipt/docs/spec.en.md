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

The current assembly entry is 4thGraph ScriptBuilder. A future spend package uses project-contract ABI v1. [Project contract interface](../../../docs/project-contracts.md)

## Receipt-specific Poseidon2 commitment

The RISC Zero 3.1.0 verifier first commits the protocol and circuit identifiers. Next, `read_slice_with_po2` takes seal words 0 through 32 and passes their Poseidon2 slice digest into `ReadIOP::commit`. [transcript.fth](../transcript.fth) computes that 32-byte digest. Its input is exactly 132 bytes in seal order, comprising the 32 globals described above followed by one little-endian u32 trace exponent. The exponent is **raw** in the seal. Both fixtures end in `12000000` for `po2 = 18`. During hashing all 33 raw words are interpreted as Montgomery BabyBear elements, including the exponent word. Script requires a canonical field representation and caps the raw exponent at 24. [Upstream transcript verifier](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/verify/mod.rs)

The Script converts the input words to ordinary BabyBear residues for arithmetic. It overwrites the rate cells for each of the three blocks (16, 16, and 1 word), zero-fills the final rate block and retains the eight capacity cells between permutations. It emits cells 0 through 7 as little-endian Montgomery words. The separate Rust reference calls the pinned SDK's `ReadIOP` and `hash_elem_slice`. Both archived receipts produced identical digest bytes in the SDK and Script. [Upstream hash suite](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/core/hash/poseidon2/mod.rs) · [Replay evidence](../versions/v0.1.0/transcript-measurements.json)

The byte comparison uses the supplied expected commitment and the seal prefix. The digest entry ends before the transcript RNG absorbs it. The separate challenge replay below covers this absorption and the commitments needed for the first sample.

## First Fiat–Shamir challenge

[first-challenge.fth](../first-challenge.fth) follows the pinned RISC Zero 3.1.0 verifier through the first element of its initial 20-element mix. It hashes the 16 ASCII bytes of each fixed identifier as 16 field elements. Starting with 24 zero cells, it absorbs the protocol digest, circuit digest and the computed 132-byte-prefix digest in that order. Each absorption adds eight digest elements to state cells 0 through 7 and permutes the state. A separate checkpoint entry reads the first lane after the globals absorption. [Upstream verifier](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/verify/mod.rs) · [Upstream RNG](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/core/hash/poseidon2/rng.rs)

The full challenge input is the first **2,180 bytes** of the existing succinct seal. The 132-byte globals and exponent prefix is followed by the code top row (bytes 132–1155) and the data top row (bytes 1156–2179). With 50 queries and a domain of at least 64 rows, each top row contains 32 digests of eight little-endian Montgomery u32 words. Script folds each row in ordered sibling pairs over five levels. It absorbs the computed code root and then the computed data root and returns cell 0 as an ordinary little-endian u32. The reference calls the SDK's `commit_circuit_info`, `read_slice_with_po2`, `verify_group` and `read_rng` methods. In the comparison entry, the expected challenge is used only by the final equality check. [Upstream top-row reconstruction](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/verify/merkle.rs) · [SDK reference](../reference/host/src/bin/risc0-transcript-reference.rs)

Both receipts matched at the post-globals checkpoint and at the first official sample. The comparison Script accepts the matching transcript inputs and rejects mismatches, including swapping the code and data top rows or replacing the globals. Code and data root reconstruction here supplies the transcript commitments. Recursion program control inclusion, Merkle openings, AIR, FRI, and later Fiat–Shamir sampling remain outside this replay. Node acceptance is untested. [First-challenge evidence](../versions/v0.1.0/first-challenge-measurements.json)

## Reproduce

From the repository root, use an existing Rust 1.94.1 toolchain and cached dependencies from the Cargo lockfile. The recorded acceptance run uses Python 3.14.10 and chain-gang 0.13.2 at the commit pinned in `tools/requirements-chronicle.txt`. The following replays use the two hashed release receipts and the deterministic SDK test helper. [Cargo lockfile](../reference/host/Cargo.lock) · [Chain-gang pin](../../../tools/requirements-chronicle.txt) · [Fixture and profile pins](../versions/v0.1.0/statements.json)

```sh
project=projects/risc0-succinct-receipt
out=workspace/risc0-446
cargo +1.94.1 build --offline --locked --jobs 2 --bins --example acceptance_fixtures \
  --manifest-path "$project/reference/host/Cargo.toml" --target-dir "$out/target"
PYTHONPATH=src:. python3 "$project/reference/replay.py" \
  --binary "$out/target/debug/fourthgraph-risc0-receipt" --native --check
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

### Replay the commitment

With the same host reference build, use the separate `risc0-transcript-reference` executable. The replay checks both the raw digest entry and the comparison entry. The comparison witness pushes the expected 32-byte digest beneath the 132-byte prefix. With the pinned chain-gang package installed, the command below also checks both full synthetic inputs in memory.

```sh
PYTHONPATH=src:. python3 "$project/reference/transcript_replay.py" \
  --binary "$out/target/debug/risc0-transcript-reference" --native --check
```

The digest Script is 97,304 bytes and the comparison lock is 97,305 bytes. Each synthetic replay has a 167-byte witness and a 228-byte spend, with a 97,369-byte parent. Both entries rebuild deterministically. The evaluator and chain-gang each accepted both fixtures and rejected 14 comparison cases across them. [Measurements and cases](../versions/v0.1.0/transcript-measurements.json)

### Replay the first challenge

Use the same locked, pre-existing SDK build. The optional `--native` flag runs the comparison Script in the already installed pinned chain-gang engine with zero-valued synthetic inputs.

```sh
PYTHONPATH=src:. python3 "$project/reference/first_challenge_replay.py" \
  --binary "$out/target/debug/risc0-transcript-reference" --native --check
```

The fully unrolled comparison lock is 2,347,198 bytes and the push-framed witness is 2,188 bytes. The 2,180-byte payload consists entirely of existing seal material. [Measurements](../versions/v0.1.0/first-challenge-measurements.json)

### Compare the S-box reduction pass

The byte-identical `c4f32470` baseline contains 72 copies of the 32,022-byte Poseidon2 permutation. Each 1,011,592-byte top-row fold contains 31 copies. Across the baseline lock, 610,246 bytes are stack opcodes, 249,198 are stack index pushes, 656,045 are modulus pushes, and 352,384 are other pushes. The two top-row ranges are part of the same bytecode totals. [Byte attribution and offsets](../versions/v0.1.0/sbox-pass-measurements.json)

The `check-first-transcript-challenge-deferred` entry keeps the four-multiply S-box addition chain and computes the full seventh power before taking its remainder. For a reduced state cell and round constant, their sum `x` satisfies `0 <= x <= 2p - 2`. The original chain and the deferred chain return the same canonical residue `x^7 mod p`, since multiplication preserves congruence under each intermediate reduction. All intermediates are nonnegative, and the biggest is below 2²²⁴ and fits in 29 signed ScriptNum bytes. The same fixed chain-gang engine checks both versions with the same rules.

Rebuilding both artifacts and replacing only the S-box fragment inside the baseline permutations accounts for the entire byte difference. The 15,336 S-boxes save four six-byte reductions each, reducing the comparison lock from 2,347,198 to **1,979,134 bytes**. The 2,188-byte witness and the original receipt prefix are identical in the two replays. Both implementations still reconstruct both roots from the seal's top rows. [Forth entry](../first-challenge.fth) · [Paired measurements](../versions/v0.1.0/sbox-pass-measurements.json)

```sh
PYTHONPATH=src:. python3 "$project/reference/sbox_pass.py" \
  --binary "$out/target/debug/risc0-transcript-reference" --native --check
```

The comparison reports the median of three runs per receipt and variant, and the peak stack in a separate instrumented development run. Chain-gang runs in memory on zero-valued synthetic inputs. Node policy and the rest of the verifier remain outside the comparison.

For each receipt, the spend transaction serializes to 2,251 bytes. The baseline parent and spend total 2,349,513 bytes. The deferred version totals 1,981,449 bytes. The acceptance matrix checks these sizes using the original lock hashes and seal prefixes. [First-pass size, stack and timing data](../versions/v0.1.0/sbox-pass-measurements.json)

### Compare the second-pass matrix

The only comparison baseline is the 1,979,134-byte first-pass artifact from `c6ff33f4`. Its earlier deferred S-box stays active in all eight variants. [first-challenge-matrix.fth](../first-challenge-matrix.fth) takes a one-byte `optimization-mask`. Use 00 for the baseline, 01 for the modulus cache, 02 for deferred external reductions, 04 for the compact M4 schedule, or the bitwise union for a combination.

- The modulus cache installs BabyBear `p` below 24 state cells. Its depth before each reduction is 24 after replacing cell 0 in a partial S-box, 25 for a full S-box result over the old state, 26 for an internal row with its sum, and 29 for an external row with four column sums. The cache is removed at exit. The cache-only permutation substitutes three-byte depth pushes and picks for five-byte literals at 933 reductions, less 57 bytes of cache setup and teardown. Reversing those substitutions gives the baseline permutation byte for byte.
- Deferred external reduction applies to the seven external layers immediately followed by a full S-box. Every cell is reduced by that S-box before the next linear layer. The biggest external representative is `112(p - 1)`. Adding a round constant puts at most `113(p - 1)` into the seventh power, whose encoded ScriptNum is at most 34 bytes. The external layers before the partial-round chain and at output still reduce their cells. The internal row sum plus weighted cell fits in eight bytes. These bounds use the existing arithmetic rules.
- The compact M4 schedule starts each row with its first product and copies the selected cell for unit coefficients. This removes the push of an initial zero and the addition to zero, and removes multiplication by one. The matrix coefficients, row order and output values are identical.

Two workers compile and check candidates in distinct directories. Each comparison uses both original receipts, reconstructs both Merkle roots from the seal, and checks the first challenge against the existing pinned SDK. The benchmark starts after those workers exit and uses three serialized, interleaved repetitions per receipt and variant. Chain-gang uses zero-valued synthetic transactions in memory. The archive records all variants, their arithmetic bounds, peak stacks, serialized sizes, medians and non-dominated masks. [Matrix evidence](../versions/v0.1.0/optimization-matrix.json)

```sh
PYTHONPATH=src:. python3 "$project/reference/optimization_matrix.py" \
  --binary "$out/target/debug/risc0-transcript-reference" \
  --work-dir "$out/pass2-matrix" --jobs 2 --native --check
```

All eight masks passed. The recorded size, stack and latency frontier is 04, 05, 06 and 07. The archive retains 00, 01, 02 and 03 for comparison. Modulus caching and linear deferral overlap by 24,192 bytes because a deferred external normalization leaves no modulus fetch to optimize. The smallest lock is **1,722,742 bytes**, with a 2,188-byte witness, a 2,251-byte spend and 1,725,057 bytes for the parent and spend together. This lock is 796,339 bytes larger than the 926,403-byte lock rejected in the repository's separate BSV Node 1.2.3 default-policy replay. BSV Node policy for this RISC Zero lock remains unmeasured. [Recorded default-policy rejection](../../../docs/chronicle-regression.md#ml-dsa-44)

### Shared verifier fixture

The shared replay uses the template and `validate-spend` adapter from #452 at `b2d4f734f199022bd4d0c6c9a5a90f245fc825f1`. Both engines receive the same `4thgraph.spend-request/1` files and report `4thgraph.spend-validation/1` verdicts. The synthetic parent output is 2,000,000 sat. The creation and spend heights are 120 and 121 with Chronicle activation set to 200. Chain-gang therefore checks the supplied inputs under pre-Chronicle rules. [Shared fixture and 0.14.0 source and lockfile pins](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/projects/goldilocks-stark-verifier/docs/spec.en.md#shared-verifier-fixture)

For each of the two original receipts, the runner checks the archived lock hash, then constructs the original witness from SDK seal bytes. The claim controls exchange the complete valid witnesses. The challenge entry uses a common lock, so each control retains its expected SDK challenge and substitutes the other receipt's complete 2,180-byte seal prefix. The development evaluator and Chain-gang 0.13.2 and 0.14.0 agree on both matches and both ordinary mismatches in each slice. [Request hashes and verdicts](../versions/v0.1.0/shared-fixture-replay.json)

| Script slice | Lock B | Unlock B | Spend B | Parent + spend B | Synthetic fee sat | Peak main / alt items | Peak payload B |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Claim binding | 738 | 135 | 196 | 996 | 98 | 5 / 0 | 234 |
| First challenge, mask 07 | 1,722,742 | 2,188 | 2,251 | 1,725,057 | 1,126 | 71 / 27 | 2,449 |

Peak stacks are measured by the development evaluator on matching inputs. The archive records one serial wall-clock sample per case for local Script execution and for each full Chain-gang CLI subprocess, including startup and request parsing. The replay covers the two Script slices with supplied prevouts. Full STARK Script verification, Node policy, mempool admission and block inclusion remain open.

After the SDK build above, use an existing Python environment with the earlier chain-gang pin for `old_python`. Create the detached fixture checkout once, then run the replay using the cached dependencies. [Earlier Chain-gang pin](../../../tools/requirements-chronicle.txt)

```sh
out="$PWD/workspace/risc0-446"
shared="$out/shared-452"
old_python="$out/python/bin/python"
git worktree add --detach "$shared" b2d4f734f199022bd4d0c6c9a5a90f245fc825f1
PYTHONPATH="$shared/src" uv run --offline --no-project --python 3.14 \
  --with-requirements "$shared/tools/requirements-verifier-replay.txt" \
  python "$project/reference/shared_fixture_replay.py" --fixture "$shared" \
  --sdk "$out/target/debug/risc0-transcript-reference" \
  --old-python "$old_python" --output "$out/shared-requests" --check
```

### Recursion control and accumulator transcript

[next-transcript.fth](../next-transcript.fth) binds the journal to the same seal prefix used to reconstruct all three trace roots. It compares the computed code root with the receipt's control ID, then folds eight siblings to the pinned recursion control root in the order specified by the unsigned eight-bit index. Both genuine receipts use index 4. [SDK inclusion check](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkvm/src/receipt/succinct.rs)

The 3,496-byte payload holds the first 3,204 seal bytes through the accumulator top row, then the 32-byte control ID, four-byte little-endian index and eight 32-byte leaf-to-root siblings. After absorbing the code and data roots, Script reads 16 mix elements, permutes to refill the rate, and reads four more. The switch from squeezing to commitment requires an extra permutation before absorbing the recomputed accumulator root. The next four cells give the constraint mix. `recursion-accum-samples` returns all 24 values as ordinary little-endian u32s. The comparison lock uses the SDK's 96 bytes in its final equality check. [SDK verifier order](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/verify/mod.rs) · [SDK RNG](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/core/hash/poseidon2/rng.rs)

Both original receipts match the SDK samples. Using the shared fixture, the development evaluator and Chain-gang 0.14.0 accepted two matches and rejected twelve ordinary mismatches in the journal binding, samples, accumulator row, control ID, index and sibling order. Each comparison lock is 2,728,733 B, each witness 3,602 B, each spend 3,665 B, and each parent plus spend 2,732,462 B. The matching development executions peak at 72 main-stack items, 30 alternate-stack items and 7,094 payload bytes. Timing is one serial wall-clock sample per case and engine. [Replay results](../versions/v0.1.0/next-transcript-measurements.json)

Reuse the pinned shared checkout from the preceding section.

```sh
cargo +1.94.1 build --offline --locked --jobs 2 --example next_transcript \
  --manifest-path "$project/reference/host/Cargo.toml" --target-dir "$out/target"
PYTHONPATH="$shared/src" uv run --offline --no-project --python 3.14 \
  --with-requirements "$shared/tools/requirements-verifier-replay.txt" \
  python "$project/reference/next_transcript_replay.py" --fixture "$shared" \
  --sdk "$out/target/debug/examples/next_transcript" --output "$out/next-transcript-requests" --check
```

The next implementation must preserve the RNG state, absorb the **check** trace commitment, sample the DEEP point, then read and commit the extension-field tap coefficients. The remaining stages are recursion AIR and quotient equality, batched Merkle openings, each FRI fold, the final polynomial and exact end-of-seal checks. A complete ABI v1/WASM package and independent default-policy node replay are still required for both statements.

One 32-digest top-row fold from the current generator measures 742,729 B. Directly appending that fold to the current lock would reach about 3.47 MB before accounting for the remaining checks. The repository's separate default-policy node replay rejected a 926,403 B lock. The full on-chain route depends on a smaller equivalent lowering and a node measurement for this profile under unchanged default policy. [Fold measurement](../versions/v0.1.0/next-transcript-measurements.json) · [Recorded node policy rejection](../../../docs/chronicle-regression.md#ml-dsa-44)

## Acceptance gates

Run the [acceptance matrix](../reference/acceptance.py) from the repository root with the pinned local chain-gang engine already installed. It covers the host and Script through the first challenge and checks the locked source, receipt and compiled Script identities before reusing archived evidence. The preceding sections give the replay entry for the shared fixture and extended transcript. If an identity changes, rerun the affected replay before reusing its evidence.

| Entry or boundary | Coverage |
| --- | --- |
| Full succinct receipt on the host | The two archived genuine SDK receipts prove the pinned image ID and exact journals. Pairing either unchanged inner proof with the other genuine journal reaches the SDK claim digest comparison and is rejected. Tests also cover image and journal encoding, the 64-byte journal and 512 KiB receipt limits, and rejection of a different suite, verifier-parameter pin, or fake receipt type. |
| Receipt and public verifier parameters | Both RISC Zero 3.1.0 receipts reproduce their exact bincode bytes after decoding. The SDK parameters round-trip with the recorded parameter digest and control root. |
| Claim Script | The stack holds the journal beneath 128 raw globals bytes. Both engines reject the other receipt's globals when the lock and journal agree. Synthetic SDK claim digests cover journals of 0 and 64 bytes, and a matching 65-byte claim is rejected. |
| Globals commitment and checkpoint | The digest accepts a 132-byte canonical prefix and a raw exponent from 0 through 24. The fresh digest and checkpoint checks use the SDK oracle and include the largest canonical BabyBear word. |
| First-challenge Script | The comparison takes the expected four-byte little-endian challenge beneath the 2,180-byte prefix. The original fixtures reproduce the SDK sample and both top-row roots. The selected mask 07 rejects either prefix with the other SDK challenge. The eight variants and the legacy lock also replay synthetic SDK samples for exponents 4 and 24, with layout and range controls. |
| Script transaction encoding | For each genuine statement, the claim and mask 07 challenge checks round-trip through the standard 4thGraph transaction codec. The tests check the referenced compiled lock and exact witness push order, then replay the decoded input in both local engines. |
| Integrated control and accumulator Script | The journal binding, eight-level control path and full mix through the accumulator commitment are checked by the new entry. Both statements reproduce the SDK samples in the shared Chain-gang 0.14.0 fixture. |
| ScriptBuilder ABI | The compiler accepts the two exact 32-byte claim bindings and one-byte optimization masks 00–07. Reserved mask bits, bad widths and missing bindings fail at build time. The valid lock hashes reproduce the archived artifacts. |
| Project-contract ABI v1 and WASM | Blocked. A complete verifier assembly package with declared slots and end-to-end assembly replay is required. |
| Complete STARK Script and BSV node | Blocked at the check commitment and DEEP point, followed by AIR, quotient and Merkle openings, FRI and exact seal consumption. Both genuine receipts require full Script and independent default-policy node replay. |

Synthetic prefixes and claim digests exercise the algebra and encoding. Proof authentication remains the job of the full host verifier or a future complete Script verifier. The current milestone is met when all implemented-entry cases pass with no stale evidence. The full-profile review gate stays blocked until both genuine statements have end-to-end Script and default-node evidence. [Recorded statuses and cases](../versions/v0.1.0/acceptance-matrix.json)

The layered checks follow ordinary positive, public-statement mismatch and encoding regressions in upstream verifier suites. The fixtures and proof checks remain specific to RISC Zero. [gnark circuit assertions](https://github.com/Consensys/gnark/blob/master/test/assert_checkcircuit.go) · [Plonky3 public-value tests](https://github.com/Plonky3/Plonky3/blob/main/uni-stark/tests/fib_air.rs) · [Pinned RISC Zero Receipt API](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkvm/src/receipt.rs)

```sh
PYTHONPATH=src:. python3 "$project/reference/acceptance.py" \
  --host "$out/target/debug/fourthgraph-risc0-receipt" \
  --sdk "$out/target/debug/risc0-transcript-reference" \
  --fixtures "$out/target/debug/examples/acceptance_fixtures" --check
```
