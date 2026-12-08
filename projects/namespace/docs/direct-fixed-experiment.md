# Direct-pay fixed-gate experiment

This is an isolated research profile, **not a production or released namespace
policy**. It ports a locally uncommitted YNS Forth snapshot into 4thGraph and
provides source compilation, a Python BID construction seam and a project
WASM BID adapter. It does not provide independent OPEN/SETTLE constructors,
wallet integration, a complete source proof or expiry recovery.

The experiment fixes an absolute earliest-delivery height at OPEN. A subsequent
BID keeps that height. It does **not** enforce 1,008 blocks after the actual
confirmation of OPEN or the latest BID. In a local node counterexample OPEN and
SETTLE were confirmed in the same block after the announced height had passed.
An instant payment made in such an auction is not made safe by a resolver later
rejecting its provenance. This profile must not be presented as implementing a
minimum public auction window.

## What is bound

The source uses the existing 4thGraph compiler and Forth; no compiled ASM is
hand-authored. The two actual predecessor outputs carry the same round, leader,
Zone, quote, absolute gate and participant-table commitment. An effective BID
spends these outputs and a distinct actual funding output in one transaction.
It reimburses the old quote, sends the six fixed prefix amounts, distributes the
remaining increase over the preceding participant weights, and creates the
next pair. Each participant's current weight is its highest valid prior quote.
Integer allocation uses differences of cumulative floors, omitting zero outputs.
At least `ceil(old_quote / 16)` must be added.

`namespace_project.direct_fixed_bid.prepare_bid` accepts full prior and
funding transaction bytes, verifies both preceding output scripts and the
committed canonical weight table, and constructs those exact ordered outputs.
It returns a frozen unsigned candidate, both covenant scriptSigs, the funding
digest for an external wallet and the actual no-change fee. The caller must
approve the fee and independently establish the exact namespace root and
lineage, current outpoints, payee eligibility and target chain view. A forged
ordinary transaction with the same scripts can satisfy local construction; a
script match is **not** provenance. A caller-supplied policy or report hash must
be independently approved. No private wallet key belongs in this library.
This experimental Python entry rejects either previous transaction body above
2,000,000 bytes; this is an implementation resource limit, not a BSV transaction
or YNS protocol limit. Supporting larger predecessors requires a separately
bounded, verified outpoint/transaction input path.
Funding Scripts containing an `OP_CODESEPARATOR` opcode are rejected, even in
an unexecuted branch: the constructor cannot infer the execution-selected
signing script. A `0xab` byte inside pushed data is not an opcode and does not
trigger this restriction.

## Project WASM BID adapter

`contract/direct-fixed` compiles this same Forth into an approved 4thGraph
project package. The project-specific request adds full predecessor and funding
transaction bytes, a canonical weight table and approved fee bounds. Each
`prepare_spend` verifies their transaction IDs against the candidate's actual
inputs, checks both predecessor outputs, regenerates the ordered payout table,
and returns standard 4thGraph ForkID ALL signing material, the funding digest,
the next table and an auxiliary context commitment. `build_script_sig` repeats
the checks and requires both the prepared material and the context to match.
The project helper independently checks both covenant preimages and the funding
preimage. The wallet signs the returned digest outside this module; the module
does not verify a wallet signature. Callers must pin and approve the manifest,
compiled policy and module and must separately authenticate namespace lineage,
chain inclusion, the current chain view, unspentness and payee eligibility.
A same-script forgery is not excluded by this adapter.

The generic 4thGraph host's high-level `prepare` helper cannot currently pass
project-specific auxiliary data. `DirectBidWasm` uses the existing low-level
`ProjectContract.call` API; no shared SDK Request or other project's ABI was
changed. Both transaction bodies are limited to 2,000,000 bytes each; the
weight table has at most the compiled profile's 545 rows of 28 bytes. The SDK's
8 MiB JSON request limit applies to their *combined hex encoding*, transaction,
and other fields, so two inputs at the separate maxima may not fit. A missing
or mismatched table fails; the chain's commitment does not ensure that the
participant table can be obtained. Computing and storing it remains a separate
availability requirement. These are implementation limits, not consensus limits.
BID transaction data and participant distribution grow with participation; this
adapter does not provide a ZK proof or compress that growth.

Build and test from a checkout containing the packager revision named in
`reference/build.py` (the build runs in a temporary clone and pins that revision):

```sh
python projects/namespace/reference/build_direct_fixed.py --fourthgraph . /tmp/yns-direct-fixed-package
PYTHONPATH=projects/namespace/reference:src python -m unittest discover -s projects/namespace/reference -p 'test_direct_fixed_wasm.py' -v
python projects/namespace/reference/verify_direct_fixed_wasm_node.py /tmp/yns-direct-fixed-package/manifest.json --manifest-sha256 MANIFEST_SHA256
```

The final command requires Apple Container and independently approved manifest
hash. It feeds WASM-produced witnesses to the existing explicit-prevout BSV
`verifyscript` replay. This is a script evaluation only, not transaction
broadcast, new mining or confirmation, and it uses raised node policy limits.

## Source and boundaries

`forth/direct-fixed-experiment/source-snapshot.json` records SHA-256 of 16
historical local Forth modules. Fourteen are copied into that directory;
`exit_pair.fth` has only its `REQUIRE` adapted to reuse the existing
`forth/paired.fth`, which in turn uses the existing `forth/settlement.fth`.
Their compiled code has been checked byte-for-byte by hash against the local
regtest profile. The original experiment was an untracked local working-tree
snapshot, not a Git commit; the snapshot manifest digest is documented, and
no source-commit provenance is asserted.

The loaded dependency closure is not a recommended final module architecture.
In particular, the weighted-Merkle and observer-based settlement modules are
required transitively but their branch code is not emitted for this fixed-gate
profile; the generated Script does not ask an observer to authorize delivery.
Refactoring requires recompiling and comparing bytes before independent node
revalidation. The 20-block lease term and six static payees are fixture values;
they are not the product's 52,500-block term or dynamically authenticated
ancestor entitlements.

## Local observations and reproduction

Use Python 3.12 and 4thGraph from this checkout:

```sh
uv run --no-project --python 3.12 --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python -m unittest discover -s projects/namespace/reference -p 'test_direct_fixed*.py' -v
```

The tests validate source digests, compile the fixture profile, construct BID
candidates and exercise wrong funding, table, fee and payees. They also
reconstruct a locally recorded BID and its two covenant witnesses, combine the
archived wallet witness, verify its signature and compare the resulting
transaction bytes. The compressed fixture contains only three public regtest
transactions, no private keys. Its compressed SHA-256 is
`ea7404ce34dfc383a30e12f528114babd0c3f9978f561c3c68ec712dac79748c`;
its uncompressed SHA-256 is
`97273935bd32efa837aa6715f8b84bdc0c45d320792cb1a070c5c3e81323e636`.
The source report SHA-256 is
`4fd5af8e74f7ab599155e6468c82d005635301465bb8dce5a27ccf80304882f3`.
The full report and untracked YNS harness are not included; the fixture replay
does not mine a new transaction or independently prove historical inclusion.

The reconstructed transaction and its three explicit prevouts can also be
checked by an isolated BSV Node v1.2.3 using Apple Container:

```sh
uv run --no-project --python 3.12 --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python projects/namespace/reference/verify_direct_fixed_bid_node.py
```

This invokes `verifyscript`, not broadcast or mining. The recorded run accepts
all three actual input Scripts, rejects the missing wallet signature at the
funding input, and rejects an altered ordered payout at both covenant inputs
even after their transaction preimages are rebuilt. The runner raises node
validation duration and policy size limits; it does not demonstrate acceptance
under a default miner's policy. Explicit prior transactions do not establish
their chain inclusion or that they are presently unspent.

The recorded, isolated Apple Container BSV Node v1.2.3 run used 4thGraph
`21adb0ead595010092436c34e3a768edde2a0b35`, 67,200-sat opening and public
fixture keys. It included rooted `ma`/`mo` paths, 1/16 BID, fixed-height
settlement, update, renew and release. The auction and Lease code were 38,149 B
and 1,712 B; sample OPEN, BID and SETTLE were about 115,458 B, 154,046 B and
78,763 B respectively. Results are from one fixed-payee fixture, include its
actual witness bytes and do not imply a production fee or policy limit.

A separate **observer-authorized** direct-pay profile at the same price floor
was measured with 1, 8 and 32 participants: OPEN about 115,197 B; final BID
absent, 154,275 B and 156,579 B; SETTLE about 115,194 B. Its final BID had
0/7/31 participant payouts. These measurements are not interchangeable with
the fixed-gate profile and show that participant outputs and table material
grow with participants. The independent system costs of proof production,
archival, first resolution and latest-chain selection are not measured here.

Before treating this profile as a candidate for deployment, independently
reviewed full lifecycle tests, actual namespace source,
dynamic payee policy, strict window/funds-recovery decision, currentness and
expiry recovery still require separate validation. See
[YNS #26](https://github.com/linzhm/YNS/issues/26),
[YNS #5](https://github.com/linzhm/YNS/issues/5) and
[4thGraph #378](https://github.com/linzhm/4thGraph/issues/378).
