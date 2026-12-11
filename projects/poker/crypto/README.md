# Six-player private dealing

[简体中文](#六人私发牌) · [Issue #404](https://github.com/linzhm/4thGraph/issues/404) · [Protocol scope](../docs/spec.en.md) · [Hold’em terminology](../CONTEXT.md)

`poker-ziffle-secp256k1-six-v1` is an experimental local crypto profile for six players, 52 cards, and six-of-six decryption. It uses the [Ziffle 0.1.0](https://docs.rs/ziffle/0.1.0/ziffle/) implementation of Schnorr key proofs, Bayer–Groth re-encryption and permutation proofs, and Chaum–Pedersen decryption proofs over secp256k1. A six-player public transcript is replayable independently of the players' local decryption secrets.

- The hand terms commit to a caller-assigned hand ID, network ID, rules digest, ordered roster and deal order. Identity authorization uses compressed SEC1 keys and compact low-S ECDSA signatures over the corresponding versioned digest. Every registration and shuffle step is authorized by its roster identity and checked cryptographically. Only that player holds its fresh ElGamal secret.
- The first shuffle is verified against the backend's exact canonical 52-card deck. Card indexes are the backend's fixed `CARDS-V1` order, where each message is the deterministic sampled scalar times the curve generator. That encoding is replayed under the pinned Cargo lock. Each later shuffle verifies against the immediately preceding encrypted deck and joint key. The hand, verified roster, ordered step, preceding deck and full next deck are bound. A shuffle proof says the shuffle preserved the plaintext multiset. Unpredictability requires an honest shuffle with secret random choices.
- A hole-card packet carries its recipient, slot, sender, token and proof. Deliver it to the player dealt that card over an authenticated private channel. That player verifies five packets and computes the sixth token locally. Each community card is revealed on the proper street with six verified tokens, including any share already released with a fold. A fold releases shares for exactly the community-card slots still required. Each decryption proof binds the hand terms, final deck, full ciphertext, sender, slot and use.
- All release and receiving APIs consult a fresh `ActivationView`. The view is a trusted application boundary for the current protected outpoint, exact binding and allowed phase. A missing or mismatched observation causes rejection. A reorg cannot recall data that has already been sent. The application must verify the current active chain and gate transport immediately before sending. #405 owns the real chain observer, actual exit authorization, and atomic connection to the funding contract.

This profile uses the backend's canonical compressed point and scalar encoding with round-trip checks. Ziffle 0.1.0 includes machine-width values in its internal transcript, so this crate requires a 64-bit target. The protocol functions require a cryptographic RNG. Deterministic keys and seeds live only in the tests. Independent security review, side-channel qualification and the deployed peer transport remain open.

The configurable peer uses `HandTerms::for_roster` and `Transcript::for_roster` for two to six seats. The ordered roster and its deal order bind the hand and set the number of registrations, shuffle steps, and decryption shares. The six-seat constructors retain the original transcript bytes. [Peer reproduction](../peer/README.md)

## Reproduce

```sh
cargo fetch --locked --manifest-path projects/poker/crypto/Cargo.toml
cargo test --offline --locked --release --manifest-path projects/poker/crypto/Cargo.toml -- --nocapture
```

The fixture exercises six distinct local actors, six public verifier instances, six shuffles per verifier, all 12 private cards, five public cards, and all four exit bundle shapes. The independent reference calculation opens the fixture's 52 ciphertexts directly with the test scalars and checks the exact canonical multiset and known order. Negative cases include an authenticated valid shuffle proof used against the wrong initial deck, noncanonical inputs, wrong key or slot, previous-hand registration, early or stale activation, replayed shuffle steps and incomplete exit bundles. The fixture's final raw deck is pinned to SHA-256 `3e95f2eced25b15c63ad131031d49058a29c3282eef2cfdf38bb1376e225642c`.

| Artifact | Bytes | Example local measurement |
| --- | ---: | --- |
| Key ownership proof | 65 | — |
| One encrypted deck | 3,432 | 52 pairs |
| One shuffle proof | 5,547 | Generation 98–105 ms. Verification of one step by six peers 249–314 ms total |
| One decryption proof and token | 98 + 33 | 10 share generations 3.2 ms total. One private hole-card reveal with six verifications 3.1 ms |

Measurements are from one release build on aarch64 macOS with Rust 1.94.1. The command prints fresh timings. Bytes exclude transport framing.

## 六人私发牌

`poker-ziffle-secp256k1-six-v1` 是六人、52 张牌、六份齐备才开牌的实验 profile。底层使用 [Ziffle 0.1.0](https://docs.rs/ziffle/0.1.0/ziffle/) 的 secp256k1 Schnorr 密钥知识证明、Bayer–Groth 洗牌证明和 Chaum–Pedersen 解密份额证明。玩家用压缩 SEC1 身份公钥和低 S ECDSA 分别认证密钥和当轮洗牌，开牌秘密留在各自客户端。

每个客户端按顺序验证六次洗牌和本手对应的联合公钥。其余五席通过认证私密通道把份额发给收到对应底牌的牌手，该牌手在本地补上自己的第六份。翻牌、转牌和河牌分别检查对应牌位的六份材料，可复用已生效弃牌交易公开的份额。弃牌提交当时仍需要的公共牌位份额，恢复期间每次发送份额都重新核对受保护状态。资金出点、链状态及弃牌与份额释放的原子执行由 #405 接线。客户端仍需核对实际链状态和发送时的权限。

可配置客户端通过 `HandTerms::for_roster` 和 `Transcript::for_roster` 接受 2–6 席。有序席位和发牌顺序绑定手牌，并确定注册、洗牌和解密门槛。原六席构造器保留既有 transcript 字节。[直连复现](../peer/README.md)

依照上面的命令可离线复验。夹具独立解密并检查完整 52 张牌，验证六席底牌、五张公共牌、各街退出包，及错初始牌堆、非规范值、错位置、旧手和保护失效等拒绝路径。证明尺寸和出证／验算测量见上表。该实现仍待独立安全审查和侧信道评估。
