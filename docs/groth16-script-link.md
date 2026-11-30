# Linking a pinned Groth16 verifier into a Script constructor

[简体中文](groth16-script-link.zh-CN.md)

A `script-builder` Forth source can include `bsv-groth16-verify` as a build-time `( script -- script )` word when a BLS12-381 linker configuration is supplied. The linked bytes are compiled from the pinned verifier Forth and VK; the word does not construct a proof or perform verification on the host.

```forth
bytes-param: tag 2 ;
: demo ( -- script )
    bsv-empty tag bsv-push op-drop
    bsv-groth16-verify op-verify op-1 ;
```

```sh
PYTHONPATH=src:. python3 -m fourthgraph.cli build demo.fth --kind script-builder \
  --entry demo --bind-bytes tag=abcd --link-groth16 link.json
PYTHONPATH=src:. python3 -m unittest -v tests.test_verifier_link
```

`link.json` has exactly `source`, `source_sha256`, `libraries` (library-name to SHA-256), `entry`, `verification_key`, `verification_key_sha256`, `public_inputs`, `script_era`, `witness_layout` and `arithmetic_plan`. Source and key paths resolve relative to the configuration file. The compiler checks these hashes, imported library set, public-input count and ranges before compilation; `details.linked_groth16` records the configuration, source, key and emitted component identities. Duplicate JSON fields, missing or wrong-sized byte bindings and an unused or data-pushed component are rejected. See the independently constructed configuration and real proof fixture in `tests/test_verifier_link.py`.

`entry` must be a non-empty string naming a Forth word defined by the verifier source or one of its imports, with the stack effect `( -- groth16-verified )`.

This check establishes that the emitted component occurs at a Script instruction boundary, not that every possible branch executes it or that its result cannot be ignored. Application authors must enforce the verification result and bind the statement to their own transaction and policy. Independently validate complete spends under the applicable Script era. This option is available on explicit CLI builds; build-request and fixed-plan documents do not yet include linker configuration. It does not generate WASM or a witness constructor.

Use optional `fp2_kernel_sha256` to pin the packaged Fp2 formula as well. Use the digest from a trusted verifier build manifest. The linker compiles from the same checked bytes and always reports their SHA-256. Older configurations without the field still build, but do not require a particular Fp2 digest.
