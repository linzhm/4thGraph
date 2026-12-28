# Application selection across languages

[中文](README.zh-CN.md) · [Reference tests](../../projects/namespace/resolver/tests/resource_app.mjs)

This is a byte-level subset of the existing #506 application interface for Rust, Go and TypeScript consumers. Only the Rust binding ships here. No release or runtime is selected.

1. The host supplies approved manifest SHA-256, original UTF-8 JSON bytes, component and the exact core Wasm bytes from its confined snapshot. Verify the digest before parsing. Preserve repeated keys for selection checks. Compare module byte count and digest, validate core Wasm, and compile only those bytes. The host owns paths, package policy, engine compatibility and execution limits.
2. Select an entry by its own key. For /1 use the session reactor with isolated WASI Preview 1. For /2 expose only declared readers from the current grant set. Missing readers stay unavailable. For /3 validate the entire selected operation map, including identity mappings, unique valid names per operation and matching resource keys. All required readers for ordinary /3 must exist before instantiation. No reader is opened during inspection.
3. Private compute is a separate /3 mode. Bind one component and one entry on a module with zero imports. Reject a different frame target. Keep its resource requirements visible to the trusted provider. This descriptor never authorizes publication. The host must check installation, operation grant and live resource identity on every use and invalidate handles on withdrawal.
4. Reuse compiled code only. Create a new store and instance per frame. Initialize the reactor as applicable, copy 1 to 8388608 input bytes into memory at the nonzero unsigned abi_buffer(length) pointer, call the selected export with length and copy out the result immediately. Interpret i64 as unsigned high 32 bits offset and low 32 bits length. Reject empty, oversized or out-of-memory transfers. Discard guest state even on failure.

[vectors.json](vectors.json) contains hex modules, exact manifest strings (decode the outer JSON once), approved lowercase hex digests and UTF-8 request/reply bytes. Each case names its module, component, entry, mode, current readers and frame target. Errors classify the first failed check for these cases. The reference runner checks acceptance and actual output. The Rust test checks selection, requirements, rejection class and transfer bounds without executing a guest.

Run from this directory with cached dependencies and the reference test runtime.

```sh
node reference.mjs
cargo test --manifest-path rust/Cargo.toml --locked --offline
```
