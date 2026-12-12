# Character Path allocation experiment

Use character Path to allocate names one character at a time. The empty root
carries 37 one-use branch flags and a prefix. An expansion spends the current
Path and creates an updated parent Path and a child Path. A registrable child
also creates the exact Free output the caller approved. A Path can end in a
hyphen as an intermediate step. A registrable name must begin and end with a
non-hyphen character. Each branch can be expanded once from its actual parent.
After the shared parent transition, separately created sibling
Paths can advance independently. The Path Script commits to the outputs and
both actual input outpoints. An external signer authorizes the funding input
after the candidate is assembled.

This experiment adapts historical YNS Path Forth and provides a Python
constructor and a project-specific WASM adapter. Pass the full serialized
Free output, including its amount and locking Script, to `compile_path`.
Before requesting a signature, the Python helper checks both full parent
transaction IDs, the selected outputs, the canonical state encoding, and the
fee bounds. For a live name, select a chain view and establish the Path
root's origin and unspent status separately. Use an independently approved
root, Path code and Free policy. A source verifier traces parent authority and
the `Free → OPEN → Lease` route. The partial YNS character-Path verifier is a
starting point. [YNS #80](https://github.com/linzhm/YNS/pull/80)

## Reproduce

```sh
PYTHONPATH=projects/namespace/reference:src uv run --no-project --python 3.12 \
  --with cryptography==50.0.0 python -m unittest discover \
  -s projects/namespace/reference -p test_character_path.py -v
PYTHONPATH=projects/namespace/reference:src uv run --no-project --python 3.12 \
  --with cryptography==50.0.0 python projects/namespace/reference/verify_character_path_node.py
```

The second command uses `verify_node.py` to start and clean up an isolated
Apple Container BSV v1.2.3 regtest node. It runs `verifyscript` against supplied
synthetic prevouts. The result covers input Script execution under the raised
node limits recorded in the receipt. Broadcasting or mining a name allocation
and tracking its live UTXO require a separate node run. The fixture uses public
keys from `namespace_project._fixture`, Path scripts compiled from Forth, and
a funding script from the 4thGraph native payment builder.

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
prevouts exercise the length boundary directly. A complete 62/63-step
namespace ancestry would require a chain replay. Both inputs of an OPEN
consuming the Path's actual Free passed. An OPEN spending a separate
synthetic Free with the same Script also passed. For this reason, a source
proof must trace the actual Free outpoint back through its Path. This OPEN
uses the older fixed 10% fixture. The experimental direct-pay BID profile
uses 1/16.

In this single fixture the Path code was 1,232 bytes, the fixed Free lock 855
bytes, and `m`/`mo` allocation transactions roughly 5.9 KB. Hyphen allocation
was roughly 4.2 KB. These sizes cover the individual fixture allocations.
[4thGraph #384](https://github.com/linzhm/4thGraph/issues/384) tracks Path
construction and input Script evaluation. A separate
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
module matches both complete bounded parent transactions to the actual input
outpoints and checks canonical Path state, branch availability, all ordered
outputs, funding value, and the fee bounds approved by the host. It returns a
Path preimage, funding digest, and context commitment. `build_script_sig`
repeats these steps and requires the same candidate and auxiliary context.
The wallet callback handles the funding signature outside the module. Follow
the same chain-view, parent-authority, and source-proof steps for the WASM
candidate as for the Python candidate.

Path states have variable-length prefixes. The manifest's `script_code_offset`
of 39 describes **only its empty-root template**; the generic high-level
`ProjectContract.prepare` assumes a fixed offset and cannot prepare arbitrary
Path states. `CharacterPathWasm` calls the existing low-level ABI and checks
the returned preimages independently against the approved Path code and actual
funding lock. Its root-only `build_script_pubkey` export does not create or
approve arbitrary state locks. The funding script must contain no executable
`OP_CODESEPARATOR`; a more general signer needs an explicit execution path.

Each raw previous transaction is capped at 2,000,000 bytes. The host also
imposes an 8 MiB combined JSON message limit and a runtime limit. The project's
Go parser reconstructs actual outputs within those bounds. The caller still
sets acceptable fees, request and transport limits, and the Free policy for
its own application.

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
explicit prevouts and raised node limits. The long-prefix case supplies its
state directly as a fixture. The transaction sizes were 5,899, 5,900 and 5,978
bytes. Test vectors also compare
Python and WASM witnesses for 75- and 76-byte state pushes on each side of the
encoding boundary and reject altered inputs, outputs, fee policy and prepared
context.
