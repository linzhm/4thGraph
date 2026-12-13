# SP1 Core compact zeta replay

[简体中文](verification.zh-CN.md)

This draft for [#447](https://github.com/linzhm/4thGraph/issues/447) compares equivalent Forth lowerings on two fixed receipts for the Fibonacci guest. The [closed #457 revision](https://github.com/linzhm/4thGraph/tree/edbe4cba7c094c494f17e4828453fb8c499a254d/projects/sp1-core-verifier) is a read-only fixture source, not a dependency to merge. The [patch](../patches/compact-zeta.patch) shortens the stack schedule for `x^7`, shares each four-lane M4 sum, consumes lanes in full rounds, and optionally uses the same permutation in the first 26 rate blocks. Historical outputs are unchanged.

| Layout | Zeta lock (bytes) | Emitted rate block (bytes) | Peak combined stack items |
| --- | ---: | ---: | ---: |
| Historical mask 15 | 924,751 | 11,399 | 39 |
| Optimized tail, mask 127 | 886,211 | 10,579 | 39 |
| Optimized prefix and tail, mask 255 | 774,931 | 10,579 | 39 |

All nine layouts accepted the two matching witnesses and rejected both exchanged statements in the local evaluator. The winning layout independently repeated the two accepts and two rejects with Chain-gang 0.13.2 at `74676b9c002c452e7f21a9ed9265f4972bef03f6`. Both 2,255-byte witnesses are unchanged; synthetic parent and spend sizes are 774,995 and 2,318 bytes. The pinned native SDK reverified both original Core receipts separately. [Layout matrix](../reference/evidence/compact-zeta-layouts.json) · [Independent results](../reference/evidence/compact-zeta-independent.json).

The 3,150 quartic evaluations amount to 1,575 full rate blocks. Multiplying by the measured 10,579 B per block projects 16,661,925 B for direct unshared absorption alone, down from 17,953,425 B. This is not a generated full transcript or a node policy verdict. The candidate only verifies through zeta and validates the local lookup sum. It does not verify the complete PCS/FRI/AIR, run a node, or establish mempool admission or block inclusion.

## Reproduce

If the exact archive is absent locally, first retrieve the retained PR ref using ordinary repository access:

```sh
git fetch --no-tags origin refs/pull/457/head
```

The assembler checks that the immutable revision is present and reads only the files required for the replay. It does not modify the checkout or start the old SDK workflow.

```sh
d=projects/sp1-core-verifier
out=workspace/sp1-compact-zeta
python3 "$d/reference/assemble.py" "$out"
r="$out/$d"
PYTHONPATH=src python3 "$r/reference/measure_zeta_layouts.py"
PYTHONPATH="src:$r/reference" python3 -m unittest discover -s "$r/tests" -v
# PY is a Python executable with the exact Chain-gang pin above.
PYTHONPATH=src "$PY" "$r/reference/measure_zeta_layouts.py" --write-requests "$out/requests"
# Expected CLI results: matched statements exit 0, exchanged statements exit 3.
for request in "$out"/requests/*.json; do
  PYTHONPATH=src "$PY" -m fourthgraph.cli validate-spend "$request"
done
```
