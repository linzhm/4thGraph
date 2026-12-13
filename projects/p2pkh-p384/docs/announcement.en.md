<!-- Publication draft for review. -->

# Mitigating secp256k1 key-recovery risk in BSV payments

A private-key recovery attack derives a secret key from its public key. For an unspent output controlled by a secp256k1 key, an attacker who recovers that secret can sign a competing spend. **P2PKH-P384**, the payment lock we built in 4thGraph, mitigates this risk by moving spending authority to P-384 for newly funded outputs. It uses the node's existing secp256k1 check to bind the owner's authorization to the actual input.

Chrome's December 2026 announcement gives one example of how key policy can change. Chrome plans to stop trusting ECDSA P-256 certificate authority keys by default in March 2027. That decision concerns P-256 and web PKI. For our BSV payment work, the design question is what happens to an output if recovering a secp256k1 private key becomes cheaper. [Chrome Security Team announcement](https://blog.google/security/keeping-https-connections-safe-in-chrome/)

## Move the owner key

In native P2PKH, a secp256k1 key authorizes spending. A new public-key hash can keep the public key out of the funding output. The public key becomes visible when a spend is broadcast, or earlier if the same key has already been disclosed. An advance in private-key recovery matters whenever that public key is available.

P2PKH-P384 keeps the pay-to-public-key-hash flow of our P2PKH-R1 work and moves owner authorization from P-256 to NIST P-384. The recipient gives the payer a chain identifier, a template version and the 20-byte `HASH160(Q)` of their canonical P-384 public key. The payer builds the output with that commitment. At spending time, the owner reveals `Q` and supplies a P-384 signature. The locking script verifies both the commitment and the signature. [NIST elliptic curve parameters](https://doi.org/10.6028/NIST.SP.800-186) · [4thGraph](https://github.com/linzhm/4thGraph)

The template identifier tells the payer which locking script to build from the 20-byte commitment. The migration is preventive. It spends an existing unspent output under its original rules and creates a new P2PKH-P384 output. The holder still needs authority under the old lock. A competing spend that confirms first consumes the old output. Recovering a lost key or funds that have already moved depends on mechanisms outside this template.

## Bind the signature to the actual spend

A P-384 signature can authorize a transaction preimage supplied to Script. The node has its own view of the transaction it is validating. PUSHTX ties those two views together.

The locking script hashes the supplied preimage to get `h = SHA256d(P)`, verifies the owner's P-384 signature over `h`, and then derives a secp256k1 signature from the same `h`. The PUSHTX private scalar and base nonce are both public constants equal to 1. Script constructs the exact signature passed to native `OP_CHECKSIG`, and the node checks it against the sighash of the actual input. A faster secp256k1 discrete-log algorithm yields information that this construction already makes public.

Write `G` for the secp256k1 generator, `n` for its group order and `r = x(G)`. The lock derives a fixed-`r` signature from `s0 = (h + r) mod n`, rejects zero, and applies low-S normalization. With `h` and the node's actual digest `z` read as big-endian integers, acceptance constrains `z` to two residues modulo `n`.

```text
z ≡ h          (mod n)
z ≡ −h − 2r    (mod n)
```

The two residues come from the points `G` and `−G`, which share an x-coordinate. The other possible x-coordinate, `r + n`, lies outside the secp256k1 field. With a fixed P-384 authorization over `h`, altering a covered transaction field requires finding an actual transaction digest in that small set. This is why cheaper secp256k1 key recovery alone leaves the spend condition intact. The argument relies on P-384 signature security, the relevant HASH160 and SHA256d properties, and the node applying the intended sighash rules. [NIST Digital Signature Standard](https://csrc.nist.gov/pubs/fips/186-5/final)

## One lock for BIP143 and OTDA

The same template supports BSV's BIP143-style ForkID digest and Chronicle's Original Transaction Digest Algorithm (OTDA). We default to BIP143 ALL for conventional payments. A wallet can select OTDA ALL when Chronicle is active in the applicable chain context. Both families support ALL, NONE and SINGLE, each with optional ANYONECANPAY. The selected mode determines which fields the signature covers. For OTDA SINGLE with no same-index output, the signer authorizes a companion BIP143 preimage that binds the spent outpoint and amount and leaves outputs free. [BIP143](https://bips.dev/143/) · [BSV Chronicle digest rules](https://docs.bsvblockchain.org/network-topology/nodes/sv-node/chronicle-release)

4thGraph compiles the lock from Forth and packages it with a WASM ABI for building outputs, recognizing the actual prevout, preparing spends and assembling unlocks from a DER signature. The calling wallet owns payment approval. It checks the recipient script and amount, change and fees against the intended payment before invoking the signer. For eligible Chronicle v2 transactions, the SDK can reconstruct the signed preimage in a shorter unlocking script.

## The locking-script cost of moving from R1

Both templates commit to a recipient public key with HASH160. The comparison below counts the locking script written into each new output.

| Template | Owner authorization | Locking script |
| --- | --- | ---: |
| P2PKH-R1 v0.8.0 | P-256 ECDSA | 41,114 bytes |
| P2PKH-P384 v0.3.0 | P-384 ECDSA | 58,527 bytes |

The P-384 template adds 17,413 bytes to each newly created output compared with the optimized R1 template. [R1 measurements](../../p2pkh-r1/versions/v0.8.0/measurements.json) · [P-384 measurements](../versions/v0.3.0/measurements.json)

We replayed all 12 P-384 signature modes with chain-gang and BSV Node 1.2.3. Test-coin lifecycles for both BIP143 and OTDA were mined on isolated regtest with raised node policy limits. Mainnet relay and physical hardware signers remain deployment checks.

P-384 adds classical security margin to the owner key. A general discrete-log advance that also weakens P-384 would change the analysis. Native P2PKH inputs in the same transaction still carry their own secp256k1 key risk, and post-quantum owner authorization remains a separate migration.
