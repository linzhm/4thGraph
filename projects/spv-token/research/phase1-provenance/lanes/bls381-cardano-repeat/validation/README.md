# Origin statement validation and threat review

The checks use a fixed historical B-compact transaction for real Script execution, a separate signed BLS `2→2` fixture for the recursive circuit, and an inert host model for a proposed statement carrier. Neither historical fixture implements the new integration between Script and Origin.

## The authenticated parent statement

A child's `SHA256d(parentRaw) == actualPrevout.txid` check makes the actual parent bytes available. Matching the chosen `TxOut` and even the entire wire effect still leaves a gap when the typed parent statement carries extra fields, such as predecessor claims or the key registry. The actual parent V needs to publish the exact statement it checked in an unambiguous location. A child then uses that value as the parent proof's expected public input. The accompanying opening supplies the chosen state and effect and must open that exact proof statement.

The first carrier candidate is one 52-byte serialized `TxOut` in the fixed model. It has zero satoshis, an `OP_FALSE OP_RETURN` template, an 8-byte tag, and a 32-byte payload. Script authenticates the raw ordered vouts through the transaction preimage. The proof statement normalizes only the payload slot to 32 zero bytes, commits the full ordered output record with its marker type, and supplies the value that must occupy that slot in the authenticated transaction. Every byte is determined either by the commitment or by the equality to it. The host model uses a SHA-256 stand-in for this shared commitment. The intended circuit-friendly commitment and policy limits await measurement.

`audit_parent_statement.py` reruns the deployed B-compact replay, then reads the actual submitted statement from each of two signed V unlocking stacks and independently checks it against the exact funded source-binding Script. It confirms the ordered input outpoints, the output satoshis and lock hashes, and the distinct states for the `25/75` and `24/76` settlements. The original stage uses a checked stack slot and its full replay includes native transaction authentication. The audit also extracts the actual verifier vin preimage and checks every byte against the signed transaction, the funded verifier amount and the terminal `ALL|FORKID` script code. Its executing outpoint is checked against the real verifier funding transaction. This is evidence about the existing B-compact invocation. The proposed marker is tested as output records in the host only. No new candidate or rejected transaction is serialized, signed or submitted. [Readback and 14 inert controls](parent-statement.json)

```sh
PYTHONPATH=/tmp/4thgraph-chain-pin:/tmp/4thgraph-cpn-webui-issue-20261130/src \
  /workspace/.bsv-dev/lab-venv/bin/python -B audit_parent_statement.py \
  --archive /workspace/spv-token-slim-confirm \
  --conservation-dir /workspace/spv-token-flexible-parallel/c
```

## Provenance and conflicting spends

The historical `25/75` and `24/76` candidates have the same authenticated input outpoints. Both pass Script with their respective proofs in isolation. The original node record confirmed `25/75`; the archive contains no submission of `24/76`. An Origin proof may vouch for the same authentic source in both candidate spends. The valid BSV chain can consume an outpoint only once. Proofs stay copyable, and the 25/75 statement already commits both token output positions. The protocol binds each use to its actual `txid:vout` so the same proof can open two different outputs without duplicating a single spent outpoint or authorizing a copy at a new outpoint. A proof of provenance alone supplies no current availability, conflict or acceptance guarantee. [Historical replay](parent-statement.json)

## Measured division of work

On the distinct BLS `25+44 → 20+49` fixture, the Origin-only BLS circuit compiles to **4,799,579 rows** and uses two real 292-byte parent receipts under independently approved legacy VKs. The full signed-wire variant measured 5,887,482 rows on the same signed fixture. Both reach P23. The minimal circuit binds all outputs to a single MiMC public element. It rejects stale public values for changed amounts or the second owner, swapped parent proofs and an absent second proof. Its current interface and fixed roles still need a BSV Script implementation. [Circuit source and replay](origin-circuit/README.md) · [Native measurements](origin-circuit/results/measured.json)

Two inert witnesses show the split precisely. With `20+50` and a freshly computed public statement the Origin circuit solves, while the actual standalone Forth conservation Script rejects that amount stack. The same Forth Script accepts `25 → 25` if the caller drops the real 44-unit input. The transaction authentication and exhaustive classification in V must run before the arithmetic. A different balanced `19+50` also passes the arithmetic check but fails the old Origin public statement. No version of these edited amounts was made into a signed transaction. [Forth and boundary controls](parent-statement.json)

## Output-shape and parent-selection checks

The new **2,033 B** standalone Script uses the original guard reconstruction to enforce two full token locks, optional approved P2PKH change, and one exact final statement output. It checks the hash of the complete ordered real output bytes. Both archived settlements supply valid token and change byte records, with and without the change slot. Inert controls with their own consistent output hashes reject malformed guards, changed V key hash, a different change recipient, nonminimal CompactSize, reordered roles, misplaced or duplicate marker, and marker payload or trailing-byte changes. Supplying a hash of normalized outputs in place of real `hashOutputs`, or omitting an output covered by that hash, also fails. Swapping only the two token roles remains structurally valid with a new expected hash. The payment statement and proof must still bind the actual ordering.

The same output predicate was connected to the original `conserve-four` Forth rule through the validated token locks rather than a separately supplied output amount list. The resulting **2,510 B** script includes the **416 B** arithmetic component and its stack adapter. Both historical distributions pass with and without change. An inert extra unit in a token lock passes the shape check with a matching locally computed hash, then fails the composed conservation check. Balanced amounts with a modified guard fail the same composed script. This test supplies the two input quantities and expected output hash at the boundary where earlier V source and transaction authentication would provide them. It does not invoke a new Origin proof or node.

A separate **405 B** predicate matches the supplied raw parent's SHA256d to the provided outpoint and parses both outputs in the fixed 494 B signed BLS fixture. Real vouts 0 and 1 select their full 128 B TxOuts. Wrong txid, vout, lock byte and nonconforming input CompactSize reject. The trusted `hashOutputs` and outpoint are supplied as component inputs for these tests. The old verified payment authenticates its inputs via the complete Script. Assembly into the new V, arbitrary parent ScriptSig lengths, and node admission of the new protocol remain untested. [Output Script and bounded parent parsing](audit_output_shape.py) · [Exact result](output-shape.json)

```sh
PYTHONPATH=/tmp/4thgraph-chain-pin:/tmp/4thgraph-cpn-webui-issue-20261130/src \
  /workspace/.bsv-dev/lab-venv/bin/python -B audit_output_shape.py
```

## Other boundaries that can invalidate the design

| Boundary | Required behavior and evidence |
| --- | --- |
| Coverage | Derive count and order from authenticated lists and consume every actual output to the end. Each actual vin receives exactly one allowed role. The Origin circuit verifies exactly the active token slots computed by Script. Native fees carry no token proof. The old V is rigid `token,V,fee,token` and the old direct parent parser only supports fixed vout 0 producers. Variable shape and nonzero vout parsing need new Script tests. |
| Genesis | A proofless base must use the approved issuance outpoint or equally strong issuance authorization, validate the authorized cap and bind its real mint outputs. Normal transfers require nonempty token slots. A copied token template or repeated exact outpoint cannot mint or replace an earlier verifier invocation. Distinct vouts can legitimately share a producer proof. |
| V authorization | Authenticate the actual V funding outpoint and exact lock, under independently approved deployment policy. A stateless policy may explicitly authorize equivalent instances. A different key, a look-alike lock with an unapproved outpoint or a token-guard escape requires a rejection test. |
| Family and framing | Pin the actual VK registry independently and enforce equality on every accepted recursive edge. Enforce typed roles, length and padding, and complete canonical keys. Measure direct-field MSM cost as well as shared-commitment Script cost. A prover-supplied hash or inactive-mask cannot replace an authenticated record. |
| Conservation and liveness | The minimal proof can carry a false payment statement if the prover is allowed to freely change the expected public input. The current V must reconstruct the expected statement and enforce all actual output amounts, sums and authorization. In the variable-shape V, sum real satoshis rather than assuming fixed token carriers cancel. Chain inclusion, the validity of the relevant Script execution, cross-history conflicts and current unspent status remain distinct evidence. |
