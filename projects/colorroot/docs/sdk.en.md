# ColorRoot SDK requirements

[简体中文](sdk.zh-CN.md) · [Protocol](spec.en.md) · [STAS measurements](stas-comparison.zh-CN.md)

Use a common BSV transaction stack with an application-specific ColorRoot policy and SPV Token's proof infrastructure. The settlement demo fixes the input order as tokens, sponsor, then zero-satoshi verifier. [Run the demo](../demo/README.md)

- STAS 3.0 provides shape-specific issuance, transfer, split and merge builders. Its separate fee input, destinations and change provide the payment construction model. [Pinned Rust SDK](https://github.com/Bittoku/bsv-sdk-rust/tree/825a8240063724deb2d2255bb979a5a553db490f)
- The 1Sat Ordinals token builder takes explicit token and payment inputs, separate change destinations and an option to leave inputs unsigned. Expose those controls in a frozen payment intent. [Pinned 1Sat SDK](https://github.com/BitcoinSchema/js-1sat-ord/blob/7256c14d400cb2a9b432a33bd6e33eb83059f522/src/transferOrdinals.ts)
- ColorRoot supplies the issuance anchor, fungible quantity rules and holder policy. The shared receipt interface uses the locally selected SPV Token proof provider and profile. [Shared receipt interface](https://github.com/linzhm/4thGraph/pull/226) · [SPV Token wallet acceptance](https://github.com/linzhm/4thGraph/issues/229)

## Local transaction API

| Operation | Current behavior |
| --- | --- |
| `build_issuance` and `check_issuance` | Build and check an unsigned issuance of 10,000 colored sats from the pinned issuer anchor and one distinct sponsor. The returned intent exposes role indexes and separate signing requests. |
| `build_transfer` | Build an unsigned `1→1`, `1→2` or `2→1` transfer from actual previous outputs, a local token-lock interpreter, intended token outputs and a fee budget. |
| `check_transfer` | Reconstruct roles from all actual inputs and outputs, run compiled Forth on decoded unit amounts and reconcile the satoshi budget. Return the audited transaction and the actual role indexes. |
| `sponsor_signing_request` | Confirm the provided key matches the sponsor's P2PKH lock and bind the signing request to the full ordered transaction. Rebuild the request after a change to the body. |
| `verify_issuance_handoff` and `verify_transfer_handoff` | Match the finalized body to the audited intent and pass the exact issuance input or token input indexes and selected token output to the shared detached-receipt verifier. |

Use one P2PKH sponsor, a positive transfer fee and return any sponsor change to the same script. Optional transfer auxiliary roles require exact approved input outpoints and ordered outputs. Transfers conserve colored satoshis. A token's exact TxOut value is its CR quantity at one unit per colored satoshi. The local token-lock interpreter opens the state for construction and preflight. Authenticating the state and its provenance requires the shared proof provider for the approved profile. [Issuance API](../reference/issuance_intent.py) · [Transfer API](../reference/payment_intent.py) · [Handoff API](../reference/zk_handoff.py) · [Shared builder and signer requests](../../../src/fourthgraph/bsv/spend.py)

From the repository root, run the quantity vectors and SDK tests.

```sh
PYTHONPATH=src python projects/colorroot/reference/check_policy.py
PYTHONPATH=src:projects/colorroot/reference python -m unittest discover -s projects/colorroot/reference -p 'test_*.py'
```

The shared verifier test runs when the checkout includes the detached-receipt module merged to `dev` in #226. The fixture reports proof unavailable. The shared interface also reports Script execution and chain observation independently. [Shared handoff tests](../reference/test_zk_handoff.py)

## Confirmed provenance API

`verify_confirmed_receipt` checks the expected outpoint, amount and holder key against the current raw transaction, the RISC Zero receipt and inclusion evidence from an adopted BSV chain. The prover uses `encode_witness` to supply the needed transaction bytes. Both paths use a locally approved issuance policy and guest image ID. [Prove and verify a confirmed output](../demo/lineage.md)

## Receipt renewal acceptance

The remaining work needs a matching ColorRoot circuit and approved proof profile for issuance, two successive single-coin payments, split and a merge of separately transferred parents. Verify and renew in isolated recipient wallets, report inclusion and spend observations separately, and measure five equal-shape hops. Exercise the false-anchor, incorrect-outpoint, duplicate-outpoint, missing-proof, wrong-signature, inflation, extra-output, swapped-statement and substituted-VK controls at their actual slots.
