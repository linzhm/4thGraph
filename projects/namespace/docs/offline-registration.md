# One local mo.yes registration

From projects/namespace, with cached Go modules, Rust 1.95 including
wasm32-wasip1, Node, Python and uv packages available, run

```sh
export GOPROXY=off GOTOOLCHAIN=local CARGO_NET_OFFLINE=true RUSTUP_TOOLCHAIN=1.95
export PYTHONPATH=reference:../../src:resolver/python:resolver/fourthgraph/namespace
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/offline_registration.py mo.yes 192.0.2.10 192.0.2.11
```

For the CLI regression replace the arguments after python with
`reference/check_offline_registration.py -v`. The first build may take longer.
Each invocation starts an isolated in-memory history. The local .yes suffix
selects the mo Path fixture only. There is no DNS or external registration.

The Python Path compiler binds a fixed synthetic root output 0 to the
experiment Free lock. Expansion consumes each path once, marks siblings
and rejects a duplicate branch. The test spends the mo Free using the existing
single-opener OPEN and SETTLE constructors without raises. It uses the public
fixture floor of 67,200 sat, gate 114 and synthetic fees. There is no live
fixed-price allocation policy. The project WASM packages check OPEN, SETTLE
and preparation of the owner UPDATE. Zone WASM verifies both apex A proofs
and the absence of an offline-policy record against the corresponding Lease
commitments. The old opening must fail after UPDATE.

The public generator key is a fixture. A matching public key checks intent
binding only. There is no private-key proof, signing, native script execution,
chain inclusion, global uniqueness or freshness assertion. The fixture uses
unsigned transaction IDs throughout. Signed descendants would need rebuilding.
A real client must authenticate the root, holder authorization and live chain
view. No changes to auction timing, payments, public resolver or DNS.

本地演练只接受 mo.yes。每次重新建立独立测试根，登记和更新均为未签名候选。
命令验证路径唯一性、持有人公钥匹配及更新前后的记录证明。不能作为真实持有人
授权、链上确权或公网解析的证据。
