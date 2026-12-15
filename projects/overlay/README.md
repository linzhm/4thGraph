# Rust Overlay host — loopback test profile

This crate depends only on tiny_http and serde_json. A module implements
TopicManager and LookupService, registers its Arc with Host, binds a loopback
ephemeral port and calls LocalServer::serve_one. No relay, signing, discovery,
peer sync, remote RPC or transaction construction. Use a single request worker
and a private index directory per verifier/view.

Host::default and the Namespace Zone module leave POST /submit disabled (501).
Host::confirmed_only requires an installed ConfirmationVerifier. The BRC-22
subset accepts binary application/octet-stream, one X-Topics name, no off-chain
values and at most 1 MiB. Only confirmed BRC-62 V1 with one canonical BUMP per
transaction in selected block order is supported by the PinnedBeef adapter.
The receiver supplies checkpoint, linked headers, counts and target. It checks
every source transaction and inclusion before invoking TopicManager::admit_first.
The default manager refuses admission. V2, Atomic BEEF, unconfirmed ancestors,
multiple topics and unsupported extensions are outside the profile.

tm_confirmed_archive stores the unchanged BEEF by final txid, output zero only.
A bounded file is synced then linked without overwriting an existing entry.
The exact same bytes are idempotent. A different package for an occupied key
is refused. An interrupted write can leave a .partial file requiring cleanup
in the isolated directory. ls_confirmed_archive uses BRC-24 JSON with query
fields txid (lowercase display hex) and outputIndex (0). It verifies the stored
bytes and checks the key again before returning an output-list.
This is a historical inclusion index only. The regtest fixture includes a
comparison OPEN with no valid name provenance. Its inclusion does not confer
Namespace rights. No claim about spendability, script validity or best chain.

Run the generic tests here, then the application's real loopback test with
curl and the existing confirmed-path-open.json archive. No archive generation
or node is needed.

```sh
cargo test --locked --offline
cd ../namespace/resolver
cargo test --locked --offline --manifest-path scripts/namespace-overlay/Cargo.toml --test confirmed -- --nocapture
bash tools/run_rust_overlay.sh
```

The last command exercises the separate read-only two-host Zone regression.
The application depends on this crate only in that direction.
