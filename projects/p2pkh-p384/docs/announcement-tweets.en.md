<!-- Publication draft for review. -->

# P2PKH-P384 posts for X

## Standalone post

P2PKH-P384 reduces exposure to secp256k1 private-key recovery attacks on BSV. P-384 authorizes spending, and a fixed public secp256k1 check binds the transaction. One lock supports BIP143 and Chronicle OTDA.

## Thread

1/7 A secp256k1 private-key recovery attack can let someone spend an output controlled by that key. We built P2PKH-P384 in 4thGraph as a preventive migration. It assigns spending authority to P-384 for new BSV outputs.

2/7 To receive a P2PKH-P384 payment, share a 20-byte HASH160 commitment and the chain and template identifiers. The payer builds the output. The recipient reveals the P-384 public key and supplies its signature when spending.

3/7 The lock still uses native secp256k1 CHECKSIG through PUSHTX. Its private scalar and base nonce are public constants. Script derives the exact signature it checks from the preimage hash already signed by the P-384 owner.

4/7 PUSHTX constrains the actual transaction digest to a small set of values. Reusing a fixed P-384 authorization after changing a covered field still requires finding a transaction digest in that set.

5/7 One lock supports BIP143 ForkID and Chronicle OTDA. BIP143 ALL is the wallet default. OTDA is available when Chronicle is active. We build the lock in 4thGraph and use the WASM ABI to recognize outputs, prepare spends and assemble unlocks.

6/7 The script-size trade-off per new output. P2PKH-R1 v0.8.0 uses a 41,114-byte lock with P-256. P2PKH-P384 v0.3.0 uses a 58,527-byte lock with P-384. Both use a 20-byte HASH160 recipient commitment.

7/7 P-384 adds classical security margin. A general advance that weakens P-384 changes the analysis too. We replayed all 12 sighash modes across two engines. Mainnet relay and physical hardware signing remain deployment checks.
