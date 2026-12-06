# Coloroot zk provenance

[简体中文](spec.zh-CN.md) · [SDK requirements](sdk.en.md) · [STAS comparison](stas-comparison.zh-CN.md)

Coloroot is a BSV fungible-asset experiment with its own fixed issuance and transfer policy. The SDK builds and checks issuance and transfers. The demo uses SPV Token verifier components for settlement and its RISC Zero proof path for confirmed issuance provenance.

The initial profile uses regtest, one asset and an initial supply of 10,000 colored satoshis. One colored satoshi is one CR. The exact token output value represents its quantity, using the standard eight-byte little-endian BSV amount field. The locally configured issuance outpoint and issuer key authorize the first output. The fresh profile must also identify the compiled contract and approved proof configuration.

| Shape | Required acceptance |
| --- | --- |
| Issuance | Verify the authorized anchor spend and signature and certify the exact initial output. |
| `1→1` | Pay the full balance and verify an onward payment spending the received output. |
| `1→2` | Bind 4,000 units of payment and 6,000 units of token change as part of the complete ordered output vector. The two token outputs total 10,000 colored sats. |
| `2→1` | Transfer each split coin separately before merging. Verify both signatures and predecessor receipts under the same issuance anchor. Consolidate 4,000 and 6,000 colored sats into one 10,000-sat output. |

## Local transaction checks

The issuance builder reserves the pinned P2PKH anchor for the issuer. It requires the corresponding issuer key, a distinct P2PKH sponsor and the fixed 10,000-unit output at `vout 0`. The anchor supplies 10,000 sats for issuance. Any excess returns to the issuer as ordinary BSV. A separate sponsor pays the miner fee. [Issuance preflight](../acceptance/reference/issuance_intent.py)

The builder resolves each actual `vin` to its previous transaction and output index. It checks the token lock against the locally selected anchor and rule and validates the authenticated colored output values with compiled Forth. All token outputs come first. The remaining outputs must match the approved auxiliary outputs in order and the sponsor's change when positive.

Exactly one ordinary P2PKH input supplies the miner fee. Change goes back to its exact P2PKH script. Optional auxiliary inputs use approved outpoints and optional auxiliary outputs use approved, complete ordered TxOuts. Both roles contribute zero token units. The sponsor pays the miner fee and net auxiliary funding. The budget reconciles the actual input and output satoshis independently of colored-value conservation. [Transfer preflight](../acceptance/reference/payment_intent.py) · [Fee budget](../acceptance/reference/fee_budget.py) · [Forth quantities](../forth/policy.fth)

## Settlement and receipt

The handoff requires the finalized transaction to match the audited body and contain a witness for each input. It checks the locally selected receipt profile, verifier build, and VK digest. It checks the actual issuance input or token input indexes in vin order, and the selected token output. The shared `verify_handoff` implementation binds the complete finalized output and the parent outpoints, then invokes the configured proof provider. Its report keeps proof, Script execution and chain observation distinct. [Coloroot handoff](../acceptance/reference/zk_handoff.py) · [Shared interface in #226](https://github.com/linzhm/4thGraph/pull/226)

The test covenant checks holder signatures, actual inputs, colored-value conservation and the complete ordered outputs in Script. Script checks the successor holder key's 33-byte encoding and compressed prefix. The SDK and recipient additionally check the secp256k1 point. Each transfer also spends a zero-satoshi verifier output. Its proof commits to the actual input outpoints and outputs of the current payment. The demo receiver checks the finalized `txid:vout`, script, amount, settlement proof and actual verifier witness. A separate regtest report verifies block inclusion and records current spend observations with their chain tip. [Settlement demo](../acceptance/replay/README.md) · [Forth covenant](../forth/settlement.fth)

In the optional CR03 batch profile, the token state records the txid of a locally approved funding transaction with six zero-satoshi verifier outputs. After authenticating the full ordered input vector, the holder script checks that the actual final input spends that transaction at `vout 0–5`. The node executes the verifier input independently. The holder witness and settlement receipt omit the batch funding transaction. The six archived transfers consume every approved slot. Continued circulation uses the separate-funding profile, which prepares a new verifier output for each transfer. [Batch Forth covenant](../forth/settlement-batch.fth) · [SPV Token batch precedent](https://github.com/linzhm/4thGraph/blob/11c919ab9f87de22ddbbb94bf701f61f6ab2d874/projects/spv-token/recursion/covenant_backtrace.py#L49-L73)

## Confirmed issuance provenance

The RISC Zero 3.1.0 guest recomputes the actual transaction IDs, follows every colored input of the selected output and authenticates the issuance anchor, fixed supply, locks, roles and amount conservation. A merge traverses both paths. The guest rejects duplicate colored spends anywhere in the graph. It authenticates the ordinary fee sponsor against the actual previous output. It checks the verifier input against the previous output in CR02 and against the approved batch outpoint in CR03.

The recipient supplies a locally approved image and policy, exact outpoint, amount and holder key. Verification reads the current transaction, proof and Merkle inclusion data. The recipient's adopted BSV chain supplies the trusted block hash and establishes consensus validity, including issuer and holder signatures and UTXO rules. The receipt reports active spend observations separately. The bounded provenance prover reads at most 64 transactions and 8 MiB of private input. The renewal guest uses the current signed transaction and one or two predecessor receipts. Independent wallets verified the archived CR03 lifecycle through the two-parent merge. [Provenance demo](../acceptance/replay/lineage.md) · [Verified CR03 receipts](../versions/v0.1.3/lineage-evidence.json)

The historical harness checks the SPV Token Groth16 archive. The demo's separate settlement Groth16 circuit commits to the current transaction and reports recursive provenance as `not_run`. [Archive check](../acceptance/reference/check_spv_archive.py)

## CR04 managed profile

The 170-byte token state contains a 136-byte asset identity, a 33-byte holder key and a one-byte status. The identity binds `CR\x04`, the issuance anchor, rule digest, verifier funding txid and 33-byte manager key in order. Status `00` is active and `01` is frozen. Unlock action `00` follows the holder transfer path. Actions `01` and `02` freeze and unfreeze a selected output. The configured manager authorizes each management spend without the holder's signature.

The actual inputs are token `vin 0`, ordinary P2PKH sponsor `vin 1` and approved zero-satoshi verifier `vin 2`. The covenant verifies signatures and the full ordered output vector. Successor `vout 0` keeps the asset, holder and full value and toggles the status. Optional `vout 1` returns ordinary change to the sponsor's script. The ordinary sponsor pays the miner fee. A frozen output cannot participate in a transfer, split or merge. A freeze consumes one exact UTXO and creates a new outpoint under the usual double-spend rules.

This test profile has six single-use verifier slots shared across management and ordinary spends. The Groth16 companion authenticates the current ForkID signing view. CR04 receipt verification uses locally approved base and renewal images. A predecessor claim binds the full serialized token output, including its status. The guest uses those states to distinguish ordinary payment from one-input, one-output management with the same holder and value. [Management Forth](../forth/settlement-managed.fth) · [Constructor](../forth/managed-constructor.fth) · [Replay](../acceptance/README.md#cr04-lifecycle-and-recursive-receipts)

CR05 specifies fresh verifier funding in a separate contract profile. It pins the SHA-256 of the complete serialized verifier lock field. At spend time the covenant resolves the authenticated final input from its raw parent transaction and checks the zero-satoshi value and lock field. Each spend can select a fresh output under that lock. It still requires fresh funding, the relevant authorizations, proof material and an ordinary fee sponsor. [CR05 covenant](../forth/settlement-managed-fresh.fth) · [CR05 replay](../acceptance/README.md#cr05-fresh-verifier-control)
