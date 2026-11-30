# Predicate bytes for the V2 complex relation

[简体中文](cpn-complex-predicate-bytes.zh-CN.md) · [V2 complex relation](cpn-complex-quadratic-v2.md)

These measurements use the four **small-coefficient** formulas from `joint-complex-quadratic/two.json`. Each is a separate zero-test predicate fragment, not a complete locking script. The input main stack, bottom to top, is `[z_re, z_im]` as ScriptNums; each fragment leaves one Boolean. The original Forth formulas calculate `x²−y²+1`, `2xy`, `x²−y²−x+y`, and `2xy−x−y+1` respectively. Each fragment ends in `OP_0 OP_NUMEQUAL` to test the residual for zero. Offsets are hexadecimal byte offsets; repeated `OP_NIP` instructions remove intermediate stack values emitted by the compiler.

`a_real`, 25 B, complete hex: `7852799578527995787894517878937677777777777777009c`

```text
00 OP_OVER  01 OP_2     02 OP_PICK  03 OP_MUL   04 OP_OVER
05 OP_2     06 OP_PICK  07 OP_MUL   08 OP_OVER  09 OP_OVER
0a OP_SUB   0b OP_1     0c OP_OVER  0d OP_OVER  0e OP_ADD
0f OP_DUP   10 OP_NIP   11 OP_NIP   12 OP_NIP   13 OP_NIP
14 OP_NIP   15 OP_NIP   16 OP_NIP   17 OP_0     18 OP_NUMEQUAL
```

`a_imag`, 17 B, complete hex: `527653799576537995767777777777009c`

```text
00 OP_2    01 OP_DUP  02 OP_3    03 OP_PICK  04 OP_MUL
05 OP_DUP  06 OP_3    07 OP_PICK 08 OP_MUL   09 OP_DUP
0a OP_NIP  0b OP_NIP  0c OP_NIP 0d OP_NIP   0e OP_NIP
0f OP_0    10 OP_NUMEQUAL
```

`b_real`, 29 B, complete hex: `785279957852799578789476557994765579937677777777777777009c`

```text
00 OP_OVER  01 OP_2     02 OP_PICK  03 OP_MUL  04 OP_OVER
05 OP_2     06 OP_PICK  07 OP_MUL   08 OP_OVER 09 OP_OVER
0a OP_SUB   0b OP_DUP   0c OP_5     0d OP_PICK 0e OP_SUB
0f OP_DUP   10 OP_5     11 OP_PICK  12 OP_ADD  13 OP_DUP
14 OP_NIP   15 OP_NIP   16 OP_NIP   17 OP_NIP 18 OP_NIP
19 OP_NIP   1a OP_NIP   1b OP_0     1c OP_NUMEQUAL
```

`b_imag`, 33 B, complete hex: `52765379957653799576557994765579945178789376777777777777777777009c`

```text
00 OP_2    01 OP_DUP  02 OP_3    03 OP_PICK  04 OP_MUL
05 OP_DUP  06 OP_3    07 OP_PICK 08 OP_MUL   09 OP_DUP
0a OP_5    0b OP_PICK 0c OP_SUB  0d OP_DUP   0e OP_5
0f OP_PICK 10 OP_SUB  11 OP_1    12 OP_OVER  13 OP_OVER
14 OP_ADD  15 OP_DUP  16 OP_NIP  17 OP_NIP   18 OP_NIP
19 OP_NIP  1a OP_NIP  1b OP_NIP  1c OP_NIP   1d OP_NIP
1e OP_NIP  1f OP_0    20 OP_NUMEQUAL
```

## What these bytes exclude

The fragments do not contain separate input range, type, or minimal-number-encoding guards; the current candidate interface checks bounded integer components and the `[-10,10]` range on the host. They also exclude four-fragment composition, the CPN graph, transaction input/output binding, authorization, and final lock wrapping. The development Script evaluator is not BSV Node; this V2 profile has no complete deliverable locking script or transaction `scriptSig` to measure.

For candidate `i`, the local candidate JSON file is 51 B; the development evaluator receives ScriptNum **stack-element payloads** `""` and `01`. These are not a serialized transaction witness and are not a `scriptSig` size. The fixed `two-complex.json` root certificate is 498 B as formatted JSON and its input to the offline checker is a fixed 288-byte wire. Compiled from the current WAT using Wasmtime 39.0.0, the independent WASM module is 1,261 B with SHA-256 `99fd8a3c770ad0862a2a06b7d2765e8b6c9303404719cce437955e8b143c7ce1`. These are **offline** data and verifier sizes; they are neither included in the predicate bytes nor an on-chain proof size.

Reproduce the complete hex, instruction bytes and offsets with the existing compiler, Script instruction iterator, and pinned Wasmtime:

```sh
PYTHONPATH=src python tools/report_complex_predicates.py
```

The compiled WASM length depends on the tool version; install the Python dependency in `tools/requirements-linear-wasm.txt`. The 25/17/29/33 B measurements do not represent formulas whose coefficients were increased to `2^40` or `2^80`.
