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

## Reuse an approved verifier package

`build --link-verifier-package link.json --package-output new-directory` is an intentionally narrow first package-link path. It accepts the BLS12-377 fixed-VK Chronicle `4thgraph.project-contract` profile with one or more `unsigned-fr-le32` inputs, a fixed lock and the `verify` path (historical `4thgraph.project-contract/1` archives such as `versions/v0.6.0/project-abi-v1/five-input.zip` are not accepted). The Forth entry uses `bsv-empty bsv-groth16-verify` and must emit **exactly** the approved package lock; a prefix, suffix or any other wrapper fails. This restriction matters: the reused WASM recognizes and prepares against the complete embedded lock, so a different surrounding script cannot safely use that module.

The link configuration contains exactly `manifest`, `manifest_sha256`, `curve`, `vk_sha256`, `script_era`, `public_arity`, and `public_codec`; `manifest` is relative to the configuration. Caller approval of the manifest digest is required. The compiler validates the manifest and all referenced file hashes and lengths, fixed slots, path, curve, VK, era, arity, codec, scalar modulus and packet size, descriptor commitment, and complete Script/body identity. It emits the ordinary build JSON, with the Script bytes and linked identities, and copies the **existing** approved ASM, Script, manifest and WASM unchanged into a new output directory. It does not invoke Go or claim to generate a new WASM. The module handles recognition, lock construction, candidate-bound preparation and witness assembly under `4thgraph.project-contract`; Script, not WASM, verifies the proof.

A full, executable neutral fixture and negative controls are in `tests.test_verifier_package_link`. It builds current-ABI packages, rebuilds twice comparing every bundle byte, runs both historical proof packets through `build_script_pubkey`, `recognize`, `prepare_spend`, `build_script_sig` and (when `tx_engine` is available) pinned chain-gang, and checks one-input packaging and mismatched identity/arity/era/descriptor or candidate rejection. Run `PYTHONPATH=src:. python3 -m unittest -v tests.test_verifier_package_link`. No node or new proof is implied.

The historical #196 381 archive can be checked with the *same* `4thgraph build` command and existing `--link-groth16` source link; optional `tests.test_verifier_link_historical_archive` needs `HISTORICAL_SPV_ARCHIVE` pointing to the public archive and the local Git object `77c46a1f7ef81f5c9a16ac51d784abea2a16dd66`. It recompiles the actual 256,635-byte verifier lock and independently replays both complete archived spends. This is a source-link parity regression, **not** the new package-link path: a compatible 381 project-contract package with the archived key and witness layout is not yet available. Generic composed outer locks, other curves and generated application WASM remain unsupported; no Token policy or transaction binding is implied by recognizing or assembling a verifier package.

To build a current-ABI five-input package and link it locally:

```sh
fixture="projects/groth16-bls12-377/versions/v0.5.0/arity-evidence/five-input-fixture.json"
mkdir -p "$DEMO"
jq '.bls12_377.vk' "$fixture" > "$DEMO/vk.json"
PYTHONPATH=src:. python3 projects/groth16-bls12-377/reference/build.py \
  --verification-key "$DEMO/vk.json" --dynamic-public --project-abi --public-plan compact-fused --output "$DEMO/approved"
manifest_sha256=$(sha256sum "$DEMO/approved/manifest.json" | cut -d' ' -f1)
printf '%s\n' ': verify ( -- script ) bsv-empty bsv-groth16-verify ;' > "$DEMO/demo.fth"
cat > "$DEMO/link.json" <<JSON
{"manifest":"approved/manifest.json","manifest_sha256":"$manifest_sha256","curve":"bls12-377","vk_sha256":"a66e51b4538f9372a570018b001045595286f40167e77c985478a6667fbcb752","script_era":"chronicle","public_arity":5,"public_codec":"unsigned-fr-le32"}
JSON
PYTHONPATH=src:. python3 -m fourthgraph.cli build "$DEMO/demo.fth" --kind script-builder --entry verify --link-verifier-package "$DEMO/link.json" --package-output "$DEMO/build-a" > "$DEMO/result-a.json"
PYTHONPATH=src:. python3 -m fourthgraph.cli build "$DEMO/demo.fth" --kind script-builder --entry verify --link-verifier-package "$DEMO/link.json" --package-output "$DEMO/build-b" > "$DEMO/result-b.json"
cmp "$DEMO/result-a.json" "$DEMO/result-b.json"
```

`$DEMO` must name a new local directory and both output directories must not exist. This example uses developer-test fixtures; approval of an example digest is not approval of a production key. The build receipt binds the Forth source digest and unchanged approved manifest digest; the copied manifest itself is not rewritten to add a new source identity. The optional SPV command is `HISTORICAL_SPV_ARCHIVE=/path/to/closed-single-v014-cofactor-regtest PYTHONPATH=src:. python3 -m unittest -v tests.test_verifier_link_historical_archive`.
