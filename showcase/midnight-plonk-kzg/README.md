# Midnight PLONK/KZG offline sample

One BLS12-381 host interop sample using the
[official Midnight verifier at `4575056a`](https://github.com/midnightntwrk/midnight-zk/tree/4575056ad96a2e70321f0bd8577dea2cd8d8b2e3/proofs).
This is not a BSV Script/WASM verifier, a Midnight ledger integration, or an
estimate of proof sizes for other circuits. The demo circuit checks one field
relation: a private value squared equals the supplied public value. It creates
a fresh randomized proof for the example witness 7 and public value 49; the
same proof and verifier material must reject the ordinary wrong value 50.

## Parameters

- The [ceremony record](https://github.com/midnightntwrk/midnight-trusted-setup/blob/3ea610263b228af24840f7b00661ee22360db6d8/README.md)
  distinguishes Filecoin's **seed SRS** from the **final Midnight** re-randomized
  powers of tau (3,221,225,856 bytes, SHA-256
  `df7a1e9fcd6d3f6e8ddd777914c40c44cd29777b769e608c0604fbfbe83121ce`).
- Use the official final-derived
  [extended catalog entry `midnight-srs-2p4`](https://github.com/midnightntwrk/midnight-trusted-setup/blob/3ea610263b228af24840f7b00661ee22360db6d8/MIDNIGHT_SRS_CATALOG.md#available-files):
  3,460 bytes, SHA-256
  `232f401fad10c7ddf8828d2aa4c85c6506c5da09795998cecaeb9f75fc8f6ada`.
  It contains LE32 `k=4`, 16 uncompressed G1 monomial points (through
  `[tau^15]G1`), 16 uncompressed G1 Lagrange points for the 16-row domain,
  then the two uncompressed G2 points `[1]G2` and `[tau]G2`.
- The loader bounds the file read and checks size, header, and the catalog hash
  before Midnight's checked `RawBytes` point decoder. This verifies identity
  with that published catalog entry, not the full derivation or the ceremony's
  contribution chain. No new ceremony or local SRS generation is used.

## Run

From this directory, provision the pinned Rust dependencies once, then run the
sample offline with a local file. The only parameter file needed is the 3,460-byte
artifact; nothing is downloaded by the binary.

```sh
cargo fetch --locked
curl --fail --location --max-filesize 3460 \
  https://srs.midnight.network/midnight-srs-2p4 -o /tmp/midnight-srs-2p4
cargo run --release --offline --locked -- /tmp/midnight-srs-2p4
```

Measured on Rust 1.94.1 (Darwin/arm64):

| Material | Bytes |
| --- | ---: |
| Extended SRS used for proving | 3,460 |
| PLONK proof, official BLAKE2b-256 transcript | 464 |
| Circuit VK, official `Processed` format | 50 |
| KZG verifier parameters, official `Processed` format | 96 |

The sample discards the proving key and full SRS before loading the two
serialized verification objects. The verifier also needs this circuit's
constraint system and the public value. In particular, the 50-byte VK is not
a self-describing circuit, and the 96-byte parameter is only the serialized
G2 element `[tau]G2`; Midnight supplies the standard generator on reload.
The verifier accepts 49 and rejects 50 at the KZG opening check. No wallet,
ledger, node, or network verification is involved.

## 简体中文

使用 Midnight 公布的最终仪式衍生参数，非 Filecoin 初始种子，无需下载
3.2 GB 完整 SRS。16 行样例仅用 3,460 B 官方参数；证明 464 B，电路 VK
50 B，KZG 验证参数 96 B。同一证明对公开值 49 通过、对 50 拒绝。这里仅
复现官方宿主验证器与公开制品的互通，不代表完整仪式审计或 BSV 链上验收。
