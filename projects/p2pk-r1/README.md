<!-- Generated from manifest.yaml with Copier. -->

# P2PK-R1 v0.1.0

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md) · [Versions](versions/index.json)

## Developer resources

P2PK-R1 lets a P-256 device key spend directly on BSV. Funding uses the full public key. The compiler precomputes points for that key and the generator, and the witness carries the current signature and transaction authorization.

[Protocol](docs/spec.en.md) · [Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks) · [Complete transactions and stack measurements](#complete-transactions-and-stack-measurements) · [Measurements data](versions/v0.1.0/measurements.json)

| Entry point | Purpose |
| --- | --- |
| `compile_lock` | Validate a P-256 public key and build its lock and matching OTDA constructor. |
| `unlock` | Ask an external signer to sign the current input digest and build the witness. |

## Algorithm and execution

On the same P-256 arithmetic and PUSHTX binding as P2PKH-R1, the fixed-key window control moves public-key validation to build time and retains the v0.8.0 window calculation.

The compiler tried unsigned and signed joint combs. It selected three signed teeth per scalar for the release fixture, with 86 rows and 85 doublings. The table stores 32 representatives. The compiler emits the lock and a constructor for the same bytes. [Forth entry](forth/p2pk-r1.fth) · [Protocol](docs/spec.en.md) · [Lee's fixed-key comparison](https://x.com/i/article/2093133411955384320)

## Reproduce the checks

Run from the repository root with the [P2PKH-R1 compiler and replay dependencies](../p2pkh-r1/forth/README.md).

```sh
PYTHONPATH=src:.:projects/p2pkh-r1/reference:projects/p2pkh-r1/forth:projects/p2pk-r1/forth python projects/p2pk-r1/forth/compile_p2pk_r1.py --candidate signed-comb-3 --public-key 048e533b6fa0bf7b4625bb30667c01fb607ef9f8b8a80fef5b300628703187b2a373eb1dbde03318366d069f83a6f5900053c73633cb041b21c55e1a86c1f400b4
PYTHONPATH=src:.:projects/p2pkh-r1/reference:projects/p2pkh-r1/forth:projects/p2pk-r1/forth bash tools/verify_node.sh --profile raised -- python projects/p2pk-r1/reference/compare.py --check-release
```

The build uses one public test key and emits both scripts in JSON. The verification command rebuilds the frozen bytes and checks the measured spend sizes on BSV Node and chain-gang. It also checks a wrong owner signature, a wrong inverse, an extra public key and changed locktime.

### One lock, two signing modes

One regtest funding transaction creates two outputs with the same 29,209 B lock and the same amount. Each sample spends one output and pays back to that lock. BIP143 ALL (`0x41`) spends output 0 in **29,533 B**. Chronicle OTDA ALL (`0x61`) spends output 1 in **34,105 B** using the OTDA constructor. Both spends were mined. The archived fixture contains the exact witnesses and references the versioned lock bytes. [Payment sample](versions/v0.1.0/fixtures/payment-sample.json)

To export all three wire transactions from the archived fixture, run the command below. It verifies with chain-gang. The release replay also runs BSV Node and checks both activation contexts and a changed-locktime rejection.

```sh
PYTHONPATH=src:.:projects/p2pkh-r1/reference:projects/p2pkh-r1/forth:projects/p2pk-r1/forth \
  python projects/p2pk-r1/reference/sample_payment.py --raw > /tmp/p2pk-r1-payments.json
```

## Complete transactions and stack measurements

### Measured results

| Construction | Lock for first fixture key | Two-input, two-output BIP143 ALL | OTDA ALL | Paired OTDA SINGLE |
| --- | ---: | ---: | ---: | ---: |
| P2PKH-R1 v0.8.0 | 41,114 B | 82,998 B | 93,612 B | 93,541 B |
| P2PK-R1, original window | 40,614 B | 81,866 B | 101,034 B | 91,401 B |
| **P2PK-R1 v0.1.0, signed comb** | **29,209 B** | **59,071 B** | **77,673 B** | **68,323 B** |

The byte count of a specialized lock can vary with its public key. The two recipient locks in the signed-comb fixture are 29,212 B and 29,221 B. The original window control has a larger OTDA ALL spend because the two different fixed-key outputs use separate constructors.

#### Comparison with Brendan Lee

Rebuilding Lee's two published signed-comb tables identifies the fixed public key. With that key, our standard lock is **29,224 B** and the opt-in compact BIP143 lock is **29,298 B**. The confirmed testnet lock is **29,584 B**. [Same-key comparison](versions/v0.1.0/brendan-comparison.json) · [Lee's funding](https://test.whatsonchain.com/tx/51c53430fe63108a2a1ddd231253df069fb424cc6f1bb0ee60b4b07792d3579a)

With one input, one `OP_TRUE` output and the same 4,600 → 4,500 sat amounts, the optional witness spends **229 B** in regtest with our public test key. Lee's testnet spend is **231 B**. On our one-input turnover fixture, the offer of a compact witness changes BIP143 ALL from **29,533 B to 29,514 B** and OTDA ALL from **34,105 B to 34,255 B**. Both paths and ordinary BIP143 passed BSV Node and chain-gang replay. [Comparison evidence](versions/v0.1.0/brendan-comparison.json) · [Lee's spend](https://test.whatsonchain.com/tx/476611a431172df767a73349522536fa78d63a83b560efbb695b853bf60b4b80)

```sh
PYTHONPATH=src:.:projects/p2pkh-r1/reference:projects/p2pkh-r1/forth:projects/p2pk-r1/forth \
  REGTEST_MIN_MINING_FEE=0.000004 bash tools/verify_node.sh --profile raised -- \
  python projects/p2pk-r1/reference/compare_brendan.py --check-release
```
