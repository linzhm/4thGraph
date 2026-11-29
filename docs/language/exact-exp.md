# Bounded exact exponential and logarithm

[简体中文](exact-exp.zh-CN.md) · [Standard library](stdlib.md)

[`stdlib/math/exact-exp.fth`](../../src/fourthgraph/stdlib/math/exact-exp.fth) provides a narrow exact representation for rational values and rational powers of `e`. It uses integers and tags, not floating-point approximations or a general symbolic algebra engine. The exponent is a runtime input, so a compiled word can be reused for different values within this profile.

From the repository root, start Gforth with the library loaded.

```sh
gforth "$PWD/src/fourthgraph/stdlib/math/exact-exp.fth"
```

Enter the following at the Gforth prompt. Use `.s` to inspect the stack.

```forth
0 1 exact-exp       \ 0 1 1 1: rational 1, status 1
1 1 exact-exp       \ 1 1 1 1: symbolic e, status 1
exact-e exact-ln    \ 0 1 1 1: rational 1, status 1

: ln-exp ( cell cell -- cell cell cell cell )
  exact-exp dup 1 = if drop exact-ln then ;
2 3 ln-exp          \ 0 2 3 1: rational 2/3, status 1
-2 3 ln-exp         \ 0 -2 3 1: rational -2/3, status 1
```

To compile `ln(exp(n/d))` to Bitcoin Script, run 4thGraph with the typed calculator entry from the repository root.

```sh
4thgraph projects/workflow-examples/exact-exp/calculator.fth \
  --entry calc-ln-exp --optimize safe
```

Stack effects, listed from bottom to top:

```text
exact-e   ( -- kind n d )
exact-exp ( n d -- kind n d status )
exact-ln  ( kind n d -- kind n d status )
```

`kind = 0` represents the rational `n/d`; `kind = 1` represents the symbolic real value `exp(n/d)`. `exact-e` leaves `1 1 1`; it does not leave a status. The returned `kind = 1` is a symbol, not a calculated numerical approximation. `exact-exp` accepts a rational exponent, returns rational one for zero and otherwise returns the symbolic exponential. `exact-ln` returns the rational exponent of a valid symbolic exponential, or zero for rational one. Fractions are not reduced, so `ln(exp(2/4))` can return `2/4`. Although `exact-exp` normalizes a zero exponent to rational one, `exact-ln` also accepts the direct symbolic input `1 0 d` and returns rational `0/d`.

The input contract for both words requires `abs(n) ≤ 360000` and `1 ≤ d ≤ 180000`. `exact-ln` accepts only kinds 0 and 1; an unknown tag is invalid. A positive rational other than one, such as `ln(2)`, returns unsupported: it is neither evaluated nor returned as a symbolic logarithm. A zero or negative rational has no real logarithm and returns undefined. These distinctions are part of this bounded interface, not a claim about all exact logarithms. Bounds and status apply to values that the execution backend can decode as cells. For example, a Script number that is too large or violates the target node's numeric encoding rules may abort execution before the word can return `-2`.

| Status | Meaning | Returned fields |
| --- | --- | --- |
| `1` | Exact value in this representation | `kind n d 1` |
| `0` | Valid input outside the implemented cases | `0 0 1 0` |
| `-1` | Mathematically undefined | `0 0 1 -1` |
| `-2` | Invalid tag, denominator, or out-of-range input | `0 0 1 -2` |

**Compare status explicitly with `1` before consuming the result.** Both `-1` and `-2` are nonzero and therefore true in Forth and Script. The example `ln-exp` consumes the status only on success; on failure it passes the failure tuple through.

## Execution boundary

The two independent [calculator](../../projects/workflow-examples/exact-exp/calculator.fth) and [caller](../../projects/workflow-examples/exact-exp/independent.fth) sources import this same library. The tests exercise the 4thGraph source evaluator, generated Script replayed by chain-gang, and Gforth when the respective dependencies are installed. Chain-gang replay is not a test against an actual BSV node. They test changing runtime inputs without recompiling the selected word; the input operation and profile remain fixed. A caller that needs authorization, transaction binding, canonical witness encoding or a checked expected output must add those constraints: the arithmetic words alone do not authenticate a transaction or enforce a particular claim.

The library does not provide arbitrary expressions, an approximate `exp`/`ln` numerical evaluator, a circuit or a WASM exponential/logarithm artifact. The current toolchain does not provide a general Forth-to-WASM backend. Compilation or simulation does not establish a network deployment or a consensus validation result.

Run the focused tests from the repository root:

```sh
PYTHONPATH=src:. python -m unittest tests.test_exact_exp_library -v
```
