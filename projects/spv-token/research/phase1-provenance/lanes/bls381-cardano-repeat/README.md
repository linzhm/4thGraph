# BLS12-381 Cardano recursion with Script transaction binding

This design starts from the Cardano P23 research lane at `63da50f28e04434c4be8b0453ea97c3de7f5fd2a`. Its primary split puts current transaction authentication, SHA-256, ownership and conservation in BSV Script. An all-BLS12-381 Groth16 circuit verifies provenance recursively. The two paths differ in how a recipient authenticates a finalized outpoint and the execution of the conservation rule.

## Transaction and state records

- `wireEffect(T)` encodes version, locktime, every ordered input outpoint and sequence, and every ordered serialized `TxOut`. It omits the unlocking scripts. The approving execution profile also binds the active verifier input index, actual verifier outpoint, verifier amount and approved lock identity.
- A `tokenState` contains the asset and issuance identifiers, satoshis, token quantity, revision, owner and canonical lock identity. A selected output uses its actual vout. An input also uses the producing transaction's complete 36-byte outpoint. A field encoding of a 256-bit byte string uses two checked 128-bit limbs.
- An `Effect` opening includes the wire effect, the exact ordered token and native roles, the corresponding input and output states, and the approved profile. For each token vin it also contains a binding to the exact typed parent proof statement. Canonical framing checks all counts, ranges, padding and byte order. The binding can carry a fixed-size commitment without accumulating parent openings from older generations.

The minimum `Origin` statement binds the approved profile and Genesis, the ordered token-input links selected from the actual vins, and the complete ordered output record. Every output is bound by its real vout and exact `TxOut` bytes, or by an authenticated commitment to those bytes. A token output also carries the canonical state that the next transfer will open. One proof commits the whole output set, so two different vouts from the same producer can open different positions in the same proof. The current Script supplies the authoritative list, counts and roles, including native inputs and outputs.

## Path A. Script validates the spend and the circuit proves provenance

The sender fixes the transaction effect, proves the business relation, inserts the proof and then finalizes the transaction. The proof is an unlocking argument of the actual verifier input in the settlement. Each token input guard authenticates its own spend, requires that same approved verifier outpoint among the transaction's actual inputs and checks its owner's authorization. Consensus executes every input, so that shared verifier can check the proof once.

The verifier requires two bindings. First, the native current-input check authenticates the `ALL|FORKID` preimage against the transaction that spends V; its current outpoint must equal the verifier slot in the authenticated ordered inputs. Second, V reconstructs the public statement from this context, including its executing outpoint, the exact token input outpoints and the complete ordered outputs. V verifies the supplied proof under precisely that reconstructed statement. The proof's public values supplied by a sender can be checked copies; execution uses the authenticated reconstruction. An approved replacement V at a different outpoint therefore requires a new statement even when it has identical lock bytes.

For the remaining inputs, V authenticates the parent bytes against the actual outpoint. At a token input it binds the parent proof's effect and selected state to the actual parent wire. It requires the parent transaction to have followed the approved issuance path or spent a verifier UTXO authorized by the profile. Authorization includes the verifier's actual outpoint and approved lineage or registry, so a copied lock at an arbitrary outpoint grants no authority. This profile uses BSV validity for the authorization and execution of accepted historical spends.

```text
V_script(current_preimage, ordered_inputs, ordered_outputs, parent_wires, openings, proof)
    authenticate ALL|FORKID for the actual V input
    check ordered lists against the authenticated hashes
    require preimage.current_outpoint == ordered_inputs[V_slot].outpoint
    require the authorized actual V outpoint and approved lock identity
    for each actual input in order:
        require SHA256d(parent_wire) == input.txid
        prevout := parse_exact_TxOut(parent_wire, input.vout)
        classify prevout using the approved token, fee and verifier grammars
        if token:
            require exactly one parent claim for this vin, including its expected public statement
            require parent_opening grants this exact vout and state
            require parent_opening.wire_effect == wireEffect(parent_wire)
            if the parent is an approved mint:
                derive its exact typed claim from the actual issuance and selected output
            else:
                authenticate the parent's actual approved V spend
                read the statement commitment actually checked by that parent V
            bind this vin to that exact typed parent statement
    require a nonempty token-input set and distinct input outpoints for a transfer
    require complete ordered outputs and checked roles
    require valid successor locks and strictly increasing revision
    require positive bounded token amounts and per-asset conservation
    require the applicable owner authorization checks on the actual inputs
    effect := encode_checked_effect(actual_inputs, normalized_outputs, bound_parent_statements, profile)
    actual_statement := Public(effect)
    require the actual marker output equals encode_marker(actual_statement)
    require VerifyBLS(origin_VK, proof, actual_statement)

Origin_circuit(effect, typed_parent_openings, parent_proofs)
    constrain all input links and the complete ordered outputs to the public binding
    for every active token slot in that binding:
        verify a parent proof for the exact expected statement of that slot
        use only the approved mint or recursive VK for the bound Genesis and profile
```

Only the approved issuance path tied to Genesis can start without token parents. Script authenticates the expected statement for each transfer vin. The circuit verifies those proofs as witnesses, so a later recipient can verify the new proof without receiving all the parent proofs. Any valid proof for the exact expected statement can fill a witness slot. Committing the proof bytes separately is needed only if the protocol assigns identity to a particular proof encoding.

The circuit binds amounts and output identities as part of the state it carries forward. Script enforces ranges, sums, outpoint uniqueness and successor rules. On the BSV-valid chain, each authenticated consumed output precedes its spender. Valid transfers can share older ancestors, and the ledger resolves conflicts between histories that spend the same outpoint differently. A valid `Origin` proof supplies provenance under this Script-enforced relation. Conservation and authorization for a real transaction depend on its authenticated Script execution. Parallel parent payments need distinct authorized verifier instances or a stateless verifier policy that deliberately authorizes equivalent instances.

A child must use the statement its actual parent V verified. Matching the parent wire effect and one output does not by itself recover the typed input-role, parent-statement or key-family data. The proposed explicit carrier is a single zero-satoshi output at a fixed position with a typed commitment payload. The parent authenticates all real outputs first, computes the statement over the canonical effect with only that payload normalized, and checks the actual payload equals the statement it verifies. The marker index, role, satoshis and entire surrounding output record are still bound. The child authenticates raw parent bytes and the actual approved V spend before reading that single marker. This avoids depending on a magic-byte scan inside executable unlocking code, and avoids putting the marker value back into its own hash. The measured marker is an offline output-record model. Its field commitment and placement still need script and node acceptance tests. [Validation and threat review](validation/README.md)

The script and circuit must share the same canonical record. Start with explicit public fields to make the boundary reviewable. This changes the VK and increases MSM work, including when those proofs are verified inside another circuit. For a compact ABI, evaluate the same field commitment over the same checked record on both sides, such as a pinned MiMC construction in BLS12-381 Fr. Script must compute that commitment from its own authenticated fields. Its arithmetic and byte cost remain to be measured. A Script-computed `SHA256(Effect)` alone cannot bind the circuit's private fields if the circuit never checks their relation to that digest.

The effect proof can be embedded in the current unlocking script because its statement omits the current final txid. Different valid encodings of the unlocking data can have the same effect and different final txids. The next Script uses the actual signed parent and selects the exact finalized `txid:vout`. A cold receiver using this path authenticates the real transaction, its actual spend of an approved V, and its inclusion under an explicit BSV chain-validity assumption or equivalent execution evidence. A Merkle inclusion alone only establishes inclusion in the referenced block. Current unspent status remains a separate chain query.

## Composing checks in V

Treat V as the enforcing lock for a single settlement. Authenticate the actual spend once and pass the resulting canonical input and output records to all required checks. A transfer can require full output shape, Forth conservation, and Origin verification in the same spend. An issuance profile can require its approved issuer authorization; a configured ordinary-fee rule can separately constrain the native change lock and fee. Select mandatory checks from the independently approved profile and authenticated operation. A witness cannot choose a weaker rule set.

Each check has an explicit main-stack and altstack contract and aborts on failure. Preserve the authenticated transaction binding and its native `CHECKSIG` tail, including the intended `CODESEPARATOR` and sighash. Every authorized token input still requires this actual V spend. The composed Script fixture passes the already-validated output amount bytes directly to the original Forth rule, with authenticated input amounts modeled at the component boundary. [Composition evidence](validation/output-shape.json)

## Two-hop output covenant

`ALL|FORKID` carries the executing input outpoint and the hash of all ordered input outpoints. After authenticating the preimage in the actual spend, V recomputes `hashPrevouts` from the supplied ordered list. It can then authenticate any direct producer byte string against that vin's wire-order txid and parse the selected vout. Parent bytes are supplied as evidence. The parser checks CompactSize widths, real input and output boundaries, and the final locktime. Authenticating the bytes identifies the entire selected locking program. Approval of the issuance or prior V execution is a separate check under the BSV validity model.

For a bounded first transfer, the two output layouts are `token, change, token, marker` and `token, token, marker`. The marker is unique and last. Rebuild both entire token guard scripts with the actual authorized V hash and the same quantity, revision and owner fields checked by the business rules. Compare every executable byte. Recognize native change by its exact approved locking script. Check numeric bounds, conservation, revision and applicable recipient instructions independently of template recognition.

Keep the actual and normalized output views distinct. First hash all actual ordered serialized TxOuts, including the real marker payload, and compare the result to the preimage's real `hashOutputs`. This hash covers the concatenated output bytes. Layout and count follow from parsing that complete sequence. Then normalize just the fixed marker payload for the proof statement. The statement must use that normalized output view throughout, including in any nested output digest. A raw preimage, real `hashOutputs` or current final txid would feed the marker back into its own statement.

For the next transfer, suppose the first transaction has a change output and its second token is `S:2`. Authenticate `SHA256d(raw S) == next.vin.txid`, parse vout 2 and the last marker, and check that the opening used for the parent proof is precisely the marker statement checked by the approved parent V. Without change, the second token is vout 1. A later hop can spend a different authorized V UTXO, and its statement binds that actual instance.

A pinned VM test checks the optional-change output layouts and reads both vouts of the separate 494 B BLS wire fixture through an authenticated parent hash. The new output and parent-selection checks are independent components. Their composition with the new proof and network admission remains an integration test. [Script component measurements](validation/output-shape.json)

## Path B. An independent recursive proof of the finalized outpoint

To retain proof-only authorization for a finalized historical outpoint, use a separate signed-transaction receipt. An `Effect` proof depends on the preceding receipts. After signing, an `Output` proof certifies the current wire and its selected state, and becomes the next parent. The SHA-256 and canonical parsing relation can be a dedicated circuit or a separately verified proof. Signature and authorization checks must be authenticated by this proof path if the receiver is independent of execution by BSV nodes.

```text
Effect(proofs_for_each_spent_output, current_effect)
    verify each preceding Output proof for its exact current vin outpoint
    check the complete current effect and token rules

Output(final_signed_transaction, effect_opening, effect_proof, selected_vout)
    authenticate the signed transaction under the approved authorization rules
    final_txid := SHA256d(final_signed_transaction)
    require wireEffect(final_signed_transaction) == effect_opening.wire_effect
    verify the current Effect proof and match the exact selected TxOut and state
    publish commitment(profile, final_txid, selected_vout, state)

Next_Effect consumes Output's proof and opening for that exact outpoint
```

Only `Effect` goes in its own transaction. `Output` is a separate receipt formed afterwards. This preserves a fixed-size handoff without creating txid self-reference. It relocates hashing and parsing to a separate proved relation. That relation must verify the arithmetic itself or prove execution of the correct Script if the receiver also wants independent conservation. A separately checked chain proof or node supplies inclusion and current availability.

## Closing the BLS-only key family

Use an independently approved registry for the typed mint, effect, output and recursive VKs. Compile dynamic key slots before setup, then compute the final registry commitment from the approved actual VKs. Every new proof carries that commitment in its public statement. The current verifier and cold receiver independently pin the registry commitment. Each recursive edge enforces the same registry and the predecessor's authorized role. A fixed historical bridge may have its own explicit key and tag. Derive the key registry before compiling the lock that pins it. Bind the final V lock hash and actual funding outpoint in a separate deployment record, so the lock never embeds a commitment that depends on its own bytes or the final funding txid. Each verifier constrains its allowed predecessor roles and canonical complete VK representation, including the pairing target, IC points, G2 points, BSB22 commitment data and ABI framing. Dynamic pairing lines are derived from checked coordinates. The base case verifies approved issuance and each real spend advances the bounded revision. If two dynamic verifiers exceed the chosen cap, evaluate a one-parent normalization circuit that outputs a common proof ABI, followed by a join with two fixed-key verifiers. Include the cost of all added proof stages in that comparison.

One Cardano BLS12-381 Phase 1 can supply compatible domains across the family. Each distinct final Groth16 circuit still needs its own Phase 2. The existing BLS archive proves mint-to-merge-to-next, with Cardano-derived parameters for the merge and local test parameters for mint and next. An entirely Cardano-derived family would also reissue the mint and bootstrap receipts under its approved keys. The Repeat stage requires VK generation before the witness can incorporate the approved self or registry commitment. [Parameter plan](parameters/README.md) · [Native BLS archive](../bls381-cardano-p23/README.md) · [Phase 2 bridge](../../p23/phase1bridge/phase2.go)

## Measurement gates

1. Use the same signed two-parent fixture for baseline and offload. Compare signed-wire BLS recursion, explicit fields and a compact field commitment. Record constraints for wire/authentication, parent pairings, dynamic VK checks and the public-input MSM. Record bytes for the Script, public statement and any extra parent opening separately.
2. Test exact outpoint binding, two different vouts from one tx, duplicate outpoint, shared ancestors and conflict handling under the stated ledger model. Change an output, swap parent receipts, replace the verifier and try a copy of an authorized-looking output with a different funding history. Use inert mismatches for rejection controls.
3. Close a two-transfer BLS loop under independently approved fixed keys, then consume both returned receipts in a new merge. Test the ordinary Script or node entry for Path A. For Path B also test a cold recipient with only the latest receipt and approved key configuration.

The historical 494 B BLS join with two fixed parent verifiers measured 5,887,482 constraints. The two fixed verifiers alone measured 4,773,995. The existing B-compact variant measures 592,072 more constraints than B-direct while adding SHA-256 of the 1,352 B business record and moving from 44 public elements to two. Its deployed Script also computes the record hash. These different fixtures establish the cost of hashing and the floor from recursion. A fixed BLS Origin-only prototype on that same signed 494 B fixture compiled to 4,799,579 rows and accepted its two real legacy parent proofs. This is 1,087,903 fewer rows than the full signed-wire fixture while both use P23. The prototypes have different output-public-statement shapes. Complete Script integration and a repeatable newly approved Origin VK family remain separate measurements. [Sizing and controls](validation/origin-circuit/results/measured.json)

## Current handoff experiments

The [Origin handoff research snapshot](validation/origin-handoff/AUDIT.md) preserves the split-transaction CPN models, native proof and Script experiments, node receipts, and the multi-input boundary review. It identifies local dependencies and unfinished recursive soundness checks.
