# ColorRoot SDK requirements

[简体中文](sdk.zh-CN.md) · [Protocol](spec.en.md) · [STAS measurements](stas-comparison.zh-CN.md)

Use a common BSV transaction stack with an application-specific ColorRoot policy and SPV Token's proof infrastructure.

- STAS 3.0 provides shape-specific issuance, transfer, split and merge builders. Its separate fee input, destinations and change provide the payment construction model. [Pinned Rust SDK](https://github.com/Bittoku/bsv-sdk-rust/tree/825a8240063724deb2d2255bb979a5a553db490f)
- The 1Sat Ordinals token builder takes explicit token and payment inputs, separate change destinations and an option to leave inputs unsigned. Expose those controls in a frozen payment intent. [Pinned 1Sat SDK](https://github.com/BitcoinSchema/js-1sat-ord/blob/7256c14d400cb2a9b432a33bd6e33eb83059f522/src/transferOrdinals.ts)
- SPV Token supplies the locally selected proof configuration, detached receipt verification and renewal. ColorRoot supplies the issuance anchor, fungible quantity rules and holder policy. [SPV Token wallet acceptance](https://github.com/linzhm/4thGraph/issues/229)

| Operation | Required contract |
| --- | --- |
| Build | Accept resolved token and BSV fee outpoints, explicit recipients and change. Return an unsigned transaction, actual slot mapping and fee statement. |
| Sign | Issue input-bound requests to independent external signers. Include the actual previous output, transaction, input index, key, sighash and digest. Rebuild authorization after a change to the frozen intent. |
| Prove and finalize | Use the approved SPV Token backend. Produce a detached credential bound to each finalized token output that the wallet may later spend. |
| Receive and renew | Verify the exact outpoint, expected quantity and owner from an empty wallet. Credit once, restore the verified record and renew from it using the required direct data for the new payment. |
| Observe chain state | Report proof, inclusion, confirmations and spend observation independently. Attribute an observation to a source and chain tip. |

Share [transaction construction and signer requests](../../../src/fourthgraph/bsv/spend.py), [wire serialization](../../../src/fourthgraph/bsv/transaction.py) and [input replay](../../../src/fourthgraph/bsv/chain_gang.py). The sole ColorRoot provenance entry is the SPV Token zk receipt. The first fresh acceptance runs issuance, two successive single-coin payments, split and a merge of distinct previously transferred parents. Include both recipient isolation and a fixed-shape five-hop measurement. Replay the false-anchor, incorrect-outpoint, duplicate-outpoint, missing-proof, wrong-signature, inflation, extra-output, swapped-statement and substituted-VK controls at their actual input or output slots.
