# Character Path allocation experiment

This experimental 4thGraph source compiles a public character Path for an
**exact caller-approved Free output**. The empty root carries 37 one-use branch
flags and a prefix. Spending a Path creates the updated parent Path and a child
Path; a registrable child additionally creates the approved Free output.
A hyphen is allowed only as an intermediate character. Outputs and both actual
input outpoints are committed by the Path Script; the funding input requires
its own authorization. Each branch can be expanded once from its actual parent.
Separately created sibling Paths can advance independently after the first
shared parent transition. Constructing the candidate and signing its funding
input are separate; the helper calls a supplied external signing callback.

The implementation is adapted from the historical YNS Path Forth. It provides
a Python construction seam and an experimental project-specific WASM ABI
described below. `compile_path` takes a serialized BSV output, including both
amount and locking Script. The Python helper checks actual full parent
transaction IDs, selected outputs, canonical state and bounded fee before
calling the signer. It cannot establish the Free policy's suitability, the
source or unspentness of a Path root, or chain selection. Node Script execution
also does not authenticate ancestry. Use a separately approved root, Path code,
Free policy and a source verifier such as the partial YNS character-Path
verifier in [YNS #80](https://github.com/linzhm/YNS/pull/80); connect and
validate the entire parent-authority and `Free → OPEN → Lease` route separately.

## Reproduce

```sh
PYTHONPATH=projects/namespace/reference:src uv run --no-project --python 3.12 \
  --with cryptography==50.0.0 python -m unittest discover \
  -s projects/namespace/reference -p test_character_path.py -v
PYTHONPATH=projects/namespace/reference:src uv run --no-project --python 3.12 \
  --with cryptography==50.0.0 python projects/namespace/reference/verify_character_path_node.py
```

The second command starts and cleans up its own isolated Apple Container BSV
v1.2.3 regtest node using `verify_node.py`. It evaluates synthetic transactions
against explicit synthetic prevouts with `verifyscript`, not broadcast,
mempool admission, fresh mining, live UTXO state, or a canonical chain. Keys
in `namespace_project._fixture` are public fixture keys. All Path scripts are
compiled from Forth; the funding script is compiled by the 4thGraph native
payment builder. The node policy limits in the receipt are raised; this does
not establish default-policy acceptance.

In the [recorded run](measurements/character-path-explicit-prevouts.json),
`m`, `mo`, sibling `b`, and intermediate `m-` passed both input scripts.
Changing the Free amount or repeating the `m` branch failed the Path input even
when signing material for both inputs was recomputed; a missing funding
signature failed the funding input. The repeated-branch case reconstructs the
complete Free, parent, and child outputs that a repeated `m` would require,
including the already-set branch flag, so output mismatch alone does not
explain the rejection. Separate synthetic Path prevouts test that adding a
non-hyphen character to a 62-character prefix succeeds, while a leading hyphen,
a terminal hyphen, and expansion of a 63-character prefix fail. These boundary
prevouts do not establish a complete 62/63-step namespace ancestry.
Both inputs of an OPEN consuming the Path's
actual Free passed. An OPEN consuming a fabricated same-script Free also
passed: **the node checks the script, not its namespace ancestry**. This last
counterexample makes the separate source proof mandatory. The OPEN uses the
older fixed 10% fixture, not the current experimental 1/16 BID profile.

In this single fixture the Path code was 1,232 bytes, the fixed Free lock 855
bytes, and `m`/`mo` allocation transactions roughly 5.9 KB; hyphen allocation
was roughly 4.2 KB. Values are not a full lifecycle, verification cost, or
production fee benchmark. [4thGraph #384](https://github.com/linzhm/4thGraph/issues/384)
tracks Path construction and input Script evaluation. A separate
[YNS regtest replay](https://github.com/linzhm/YNS/blob/cf5f8ef7283b49832a0a7e78ca85b796990237b1/docs/confirmed-character-path-open.md)
mined the Path to `mo` and its legacy fixed-slot OPEN from a pinned test root.
It checked that the confirmed OPEN consumed the exact Free produced by that
Path. Work on the [common host](https://github.com/linzhm/4thGraph/issues/386),
[direct-pay auction flow](https://github.com/linzhm/4thGraph/issues/378), and
[ordinary delegation and current control](https://github.com/linzhm/YNS/issues/75)
has separate acceptance criteria.

## Path WASM experiment

`contract/character-path` builds a project-specific WASM from the same Forth
with the exact Free output fixed by its fixture policy. The host must approve
the manifest and independently chosen Path/Free policy. For `expand`, the
module verifies both complete bounded parent transactions against the actual
input outpoints, canonical Path state, branch availability, the complete ordered
outputs, funding value and host-approved fee bounds. It returns the Path
preimage, funding digest and a context commitment; `build_script_sig` repeats
the checks and rejects changed candidate or auxiliary context. The separate
wallet callback signs the funding input; the module does not validate or hold
that signature. This establishes neither Path ancestry nor current unspentness,
chain selection, parent authorization, or Free-to-Lease provenance.

Path states have variable-length prefixes. The manifest's `script_code_offset`
of 39 describes **only its empty-root template**; the generic high-level
`ProjectContract.prepare` assumes a fixed offset and cannot prepare arbitrary
Path states. `CharacterPathWasm` calls the existing low-level ABI and checks
the returned preimages independently against the approved Path code and actual
funding lock. Its root-only `build_script_pubkey` export does not create or
approve arbitrary state locks. The funding script must contain no executable
`OP_CODESEPARATOR`; a more general signer needs an explicit execution path.

Both raw previous transactions are individually capped at 2,000,000 bytes;
the host also imposes the 8 MiB combined JSON message limit and a runtime
limit. The Go module's bounded parser reconstructs actual outputs; this is an
experimental project adapter, not a claim of a generalized SDK parser. A
caller must separately enforce its own acceptable fee, request and transport
limits. Approving a project bundle is not a proof of policy suitability.

Reproduce from this checkout, with `uv`, Node, Go and Apple Container:

```sh
PYTHONPATH=projects/namespace/reference:src uv run --no-project --python 3.12 \
  --with cryptography==50.0.0 python -m unittest discover \
  -s projects/namespace/reference -p test_character_path_wasm.py -v
PYTHONPATH=projects/namespace/reference:src uv run --no-project --python 3.12 \
  --with cryptography==50.0.0 python projects/namespace/reference/verify_character_path_wasm_node.py
```

The [receipt](measurements/character-path-wasm-explicit-prevouts.json) covers
WASM-built `m` and `mo` inputs, an expansion from a synthetic 39-byte prefix
using `PUSHDATA1`, and a missing funding signature on BSV v1.2.3. All cases use
explicit prevouts and raised node limits, without broadcasting or mining; in
particular, the synthetic long prefix has no proven ancestry. The byte sizes
(5,899, 5,900 and 5,978 bytes in this fixture) are transaction sizes, not
first-lookup bandwidth or a production cost estimate. Test vectors also compare
Python and WASM witnesses for 75- and 76-byte state pushes on each side of the
encoding boundary and reject altered inputs, outputs, fee policy and prepared
context.
