# Rust Overlay host — local read-only slice

This crate depends only on tiny_http and serde_json. A module implements
TopicManager (topic identity only) and LookupService, registers its Arc with
Host, binds a loopback ephemeral port and calls LocalServer::serve_one.
The module owns authority selection, proof validation and indexing.
POST /lookup consumes BRC-24 JSON service/query and returns freeform/result
or an empty output-list. No aggregation, discovery, peer replay, persistent
storage, BEEF hydration or transaction verification is implemented.
POST /submit returns HTTP 501. Topic registration grants no admission rights.
For controlled tests only, with a single request worker per server.

Run `cargo test --locked --offline` here. The first module and its end-to-end
test live in ../namespace/resolver/scripts/namespace-overlay and
../namespace/resolver/tools/run_rust_overlay.sh. The dependency points
from the application to this crate only.
