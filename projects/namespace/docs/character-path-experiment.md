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

The implementation is adapted from the historical YNS Path Forth. It is a
Python construction and Forth compilation seam; **there is no Path WASM ABI
in this slice**. `compile_path` takes a serialized BSV output, including both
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
production fee benchmark. The ordinary path, all auction rules, fresh-node
chain inclusion, parent delegation, WASM interfaces, and currentness remain
open under [4thGraph #384](https://github.com/linzhm/4thGraph/issues/384) and
[YNS #75](https://github.com/linzhm/YNS/issues/75).
