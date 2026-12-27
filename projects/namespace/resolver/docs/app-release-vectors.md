# Offline App release vectors (candidate)

For the existing single-component yns.4thgraph-project/1 bundle, carry
release.json and release.sig separately. Neither is a package member.
The UTF-8 JSON object has exactly five unique string fields:

* schema equals 4thgraph.app-release/1.
* publisher is the lowercase hex of a 33-byte compressed secp256k1 public key.
* component equals the selected components key.
* version is a nonempty release identifier compared exactly.
* manifest_sha256 is lowercase SHA-256 hex of the exact manifest bytes.

Let raw be the original release.json bytes including any final newline.
Hash ASCII 4thgraph.app-release/1 (no terminator), followed by the byte
length of raw as unsigned 64-bit big-endian, then raw, using SHA-256 once.
Verify that prehash with secp256k1 ECDSA. release.sig is exactly 64 bytes,
big-endian r and s (32 each), low-S only. Do not reserialize the JSON.

The owner independently selects publisher, component, version and manifest
digest. Compare all four, verify manifest bytes and apply the existing ABI,
entry and module checks to the exact selected bytes. A verified release
grants no execution, resources or funds. Unsigned legacy bundles remain
unverified on the old path. No registry, Namespace lookup or /2 is needed.

## Replay

From projects/namespace/resolver with the candidate overlaid:

```sh
cargo +1.95 test --offline --locked --test app_release replay -- --nocapture
d=tests/fixtures/app-release
printf hello | node --no-warnings fourthgraph/namespace/call.mjs "$d/manifest.json" "$(shasum -a 256 "$d/manifest.json" | cut -d' ' -f1)" channel echo
```

The CLI prints hello without consulting release evidence. The Rust test
checks the release boundary only. It does not replace the full loader.
The vectors.json owner is a synthetic external selection for all cases.
Paths name shared fixture bytes. For each case stage the chosen manifest
as manifest.json and module as module.wasm, keeping statement and signature
outside that directory. digest is the correct prehash even for invalid
signatures. Only verified accepts. Other labels explain the first failing
check in the Rust replay. Consumers may reject earlier.
B, v2 and reissued are correctly signed but outside the owner selection.
The replacement reactor is valid and the same length as the original.

Optional deterministic regeneration using public test-only scalars
(32 copies of 0x41 and 0x42 respectively), with a fresh output path:

```sh
out=$(mktemp -d)
VECTOR_OUT="$out/vectors" cargo +1.95 test --offline --locked --test app_release generate -- --ignored
diff -r tests/fixtures/app-release "$out/vectors"
```
