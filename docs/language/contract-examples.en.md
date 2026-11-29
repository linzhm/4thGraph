# Assertions, transactions and proofs: worked examples

[简体中文](contract-examples.md) · [Language and assertion design](contract-language.en.md) · [Current language specification](specification.md)

These examples check the proposed semantics and compilation conditions with concrete values. Apart from the existing Forth words explicitly identified below, the graphs, transactions, proofs and verdicts are **hand-worked test vectors**: they are neither runnable 4thGraph syntax nor results from an executed node or prover. `P = txid:vout` denotes a particular output; `Verify(π, s)` means checking proof `π` for statement `s` under specified parameters. Proof verification, input-script execution, complete transaction validation, chain inclusion and current unspent status are separate checks.

## The same computation and the u32 boundary

The existing [counter.fth](../../projects/proof-counter/counter.fth) defines `advance`, which increments a `u32` modulo 2³², and `decide`, which selects `review` when the new value is less than 20 and `settle` otherwise. The existing [workflow.fth](../../projects/proof-counter/workflow.fth) and [verify-state.fth](../../projects/proof-counter/verify-state.fth) use these words for a workflow and a verification relation respectively; this does not mean the current compiler can lower an arbitrary workflow to an arbitrary proof system.

| Current | `advance` result | `decide` result | Expected relation |
| ---: | ---: | --- | --- |
| 18 | 19 | `review` | Holds |
| 19 | 20 | `settle` | Holds |
| 4,294,967,295 | 0 | `review` | Holds, with wraparound |
| 19 | 19 | `review` | Does not hold: both result and route are wrong |

Comparing Script and proof implementations requires the same types, ranges, wraparound, failure behavior and authorization. Agreement on finite test vectors alone is not a proof of equivalence for every input.

## Splitting must not silently change atomicity

Suppose a business rule requires one atomic transition to consume `A` and produce two independently observable successors, `B` and `C`:

```text
Allowed business states: {A} ──transition──> {B, C}
```

A candidate splits this into `T1: {A} → {B, I}` and `T2: {I} → {C}`. After `T1`, `B` can already be observed or spent, and the submitter might never submit `T2`; the prefix `{B, I}` therefore violates the requirement that B and C appear together. Even if the eventual result is `{B, C}`, the candidate must be excluded when atomicity is required. Compare this split only when the business policy explicitly permits and validates the intermediate state, pause and recovery.

Another candidate can consume multiple existing actual inputs and create B and C in **one** transaction. It must still force the required inputs to participate, check their authorization and constrain the outputs; being in one transaction does not automatically let each script constrain other inputs. Different deployments may use different outpoints: compare business semantics under an explicit deployment mapping and fee accounting, not allegedly identical transaction bytes or outpoints.

## The local guarantee of `SINGLE|ANYONECANPAY`

This is a hypothetical ForkID/BIP143 vector, not an executed transaction. `A` and `B` are distinct available inputs and `X` and `Y` their paired outputs. Suppose A's script requires only Alice's valid `0xc3` (`SINGLE|ANYONECANPAY`) signature and a local paired-output assertion under that mode, with no additional check over the other input or output:

```text
Original: inputs [A: 1000, B: 1000]  outputs [X: 900, Y: 900]
Modified: inputs [A: 1000]           outputs [X: 900]
```

If version, locktime, A's outpoint, amount, sequence, `scriptCode` and the complete serialized X remain unchanged, A's `0xc3` preimage is unchanged. Once B and Y are removed, B's script is no longer among the inputs to execute. The example differences are 200 and 100 satoshis respectively, but actual transaction validity, adequate fees and node admission still require independent checks. A's local check alone therefore cannot ensure that B participates and Y is created.

Likewise, changing `[A, B]` and `[X, Y]` **together** to `[B, A]` and `[Y, X]` leaves A's ForkID `0xc3` preimage unchanged when the stated fields remain unchanged; A's index is not separately committed. Other signatures and scripts may forbid the resulting transaction, so this does not establish that the reordered transaction as a whole is valid.

If the business rule requires A, B and ordered outputs `[X, Y]` together, each necessary lock that could otherwise be spent alone can require an authenticated `0x41` (ForkID `ALL`) context and check the actual ordered inputs and outputs against the rule, or use an equivalently proved enforcement mechanism. The policy must say whether additional inputs or outputs are allowed. A signature mode only defines coverage: the contract must also compare committed hashes against the actual complete vectors and meet Alice's and Bob's respective authorization requirements. PELS-style preimage authentication is not either owner's authorization by itself.

## Combining proofs

**AND.** The intended claim is `∃m. (m = x + 2) ∧ (y = 2m)`. Suppose two individually valid proofs assert:

```text
π₁: x = 5, m₁ = 7, and m₁ = x + 2
π₂: m₂ = 9, y = 18, and y = 2m₂
```

Both proofs can be valid, but they do not establish the conjunction: their intermediate values differ. For `x = 5`, the first relation requires `m = 7`, so the second would require `y = 14`, not 18. The composition must verify the same `m`. If it uses a commitment instead of public `m`, both relations must constrain the same domain-separated commitment and a valid opening, with the same canonical encoding and range; comparing residues in different proof fields is insufficient. A commitment does not necessarily hide a low-entropy value.

**OR.** The business assertion is `x > 0`. Candidate A proves `x > 0`; candidate B proves only `x ≥ 0`. For `x = 0`, B's proof may be valid but the business assertion is false, so B is not an unconditional replacement. A choice is legal only when each alternative satisfies the required relation, context, authorization and privacy, or an explicit business guard proves that the branch satisfies those requirements within its permitted domain. Runtime choice additionally requires that the deployed lock actually contain and constrain the chosen branches and verification parameters.

## Recursive provenance with multiple parents

Let `G` be an application-specified **issuance anchor** and `R` an asset rule identity; neither is automatically the blockchain genesis block. Suppose state outputs `P` and `Q` carry quantities 4 and 6, and transaction `T` actually consumes P, Q and a regular fee input F to produce asset output `S = T.txid:vout` with quantity 10. This example permits neither minting nor burning.

Assume two provenance proofs have public statements `(G, R, P, state(P))` and `(G, R, Q, state(Q))`. Using them to establish T's asset successor requires all of the following:

1. Verify each proof with the fixed rule, statement encoding and verification parameters, and bind it to the actual complete P or Q outpoint and state. A valid proof for P cannot replace the proof for Q.
2. Authenticate T's complete actual input vector and ordered outputs. For each outpoint, authenticate the complete parent TxOut using the corresponding actual parent transaction and `vout`; classify every input under the fixed asset rule, including checking that F is an allowed fee input. Do not trust a witness-supplied subset of token inputs.
3. Verify provenance for **every actual token parent**, required owner authorization, the transition rule and all relevant outputs. Here that includes 4 + 6 = 10, S's index and state, and the absence of unauthorized asset outputs. If P and Q must participate together, enforce the input set as described above.
4. Verify the issuance base case: each provenance chain reaches the issuance condition specified and authorized by G. The proof relation alone does not establish block inclusion or current unspent status.

With ForkID `0x41`, the authenticated current-input preimage can commit the complete ordered outpoint vector and complete ordered outputs; amounts and parent scripts for other inputs still require separate authentication. A hash of a witness-supplied preimage is not authenticated current transaction data, and the signature-preimage digest is not the full transaction txid. Each actual input script must still pass consensus validation.

If a later proof `πT` claims `S = T.txid:vout`, finish all of T's unlocking scripts and signatures and finalize T first; then generate `πT` off chain for a subsequent transaction. Placing `πT` in T's unlocking script while requiring it to claim T's full txid would create self-reference. This specifies an inductive relation to verify; the example has not executed a recursive proof and does not establish the existence of a general recursive-proof backend.

## Fixed statements, dynamic statements and privacy

If a proof states only a public mathematical fact independent of a transaction, policy may allow the same valid proof to be read more than once; reuse is not inherently wrong. If the assertion instead requires that a **particular current outpoint** is spent with authorization and that the result is tied to this transaction, the proof or composed assertion must match the actual outpoint, relevant context and state to the authenticated transaction. Replaying it for another outpoint must fail the complete assertion.

A fixed-statement verifier fixes some public parameters in the deployed artifact; a dynamic-statement verifier reads them from permitted runtime public inputs. Both must verify the same business relation, verification key, public-input encoding and actual transaction binding. Fixed versus dynamic says nothing by itself about zero knowledge. On-chain plaintext Script witnesses and the publicly disclosed assignment of transparent R1CS cannot satisfy a policy that hides those values; a transparent STARK setup does not automatically provide zero knowledge either. Even a configuration with a zero-knowledge property can reveal public inputs, transactions, proof sizes and other public metadata.
