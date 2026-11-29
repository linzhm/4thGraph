# Bounded exact trigonometry

[简体中文](exact-trig.zh-CN.md) · [Standard library](stdlib.md)

[`stdlib/math/exact-trig.fth`](../../src/fourthgraph/stdlib/math/exact-trig.fth) provides nine Forth words for a finite set of exact trigonometric values. They use integer arithmetic and a small angle table; they do not approximate arbitrary angles.

From the repository root, start Gforth with the library loaded.

```sh
gforth "$PWD/src/fourthgraph/stdlib/math/exact-trig.fth"
```

Enter the following at the Gforth prompt. Use `.s` to inspect the stack.

```forth
30 1 sin-deg    \ leaves 1 0 0 2 1, i.e. 1/2 with status 1
1 6 sin-pi      \ the same angle, expressed as (1/6) pi
```

To compile sine in degrees to Bitcoin Script, run 4thGraph with the typed calculator entry from the repository root.

```sh
4thgraph projects/workflow-examples/exact-trig/calculator.fth \
  --entry calc-sin-deg --optimize safe
```

Each of `sin-deg`, `cos-deg`, `tan-deg`, `sin-pi`, `cos-pi`, `tan-pi`, `sin-rad`, `cos-rad`, and `tan-rad` has the same stack effect, shown bottom to top:

```text
( numerator denominator -- p sign radicand result-denominator status )
```

For status `1`, the value is `(p + sign × sqrt(radicand)) / result-denominator`. A rational value has `sign=0`; for example `45 1 cos-deg` returns `(0, 1, 2, 2, 1)`, representing `√2/2`. The first four fields use the same real-radical form as the separately designed quadratic certificate, but they do not introduce a Forth radical type or form a complete quadratic certificate: that certificate also carries its own model, domain and root metadata, and is verified separately.

| Status | Meaning | Returned fields |
| --- | --- | --- |
| `1` | Exact value | The four value fields above |
| `0` | Valid input, outside the finite table | `0 0 0 1 0` |
| `-1` | Mathematically undefined | `0 0 0 1 -1` |
| `-2` | Invalid input or outside the stated input bounds | `0 0 0 1 -2` |

**Compare status explicitly with `1` before using the value.** Both `-1` and `-2` are nonzero and therefore true to Forth `IF` and Script truth tests; treating status directly as a Boolean accepts errors. For example, `dup 1 =` produces the success flag while preserving status for the caller to handle.

Bounds and status apply to values that the execution backend can decode as cells. For example, a Script number that is too large or violates the target node's numeric encoding rules may abort execution before the word can return `-2`.

The units and input bounds are part of the interface:

| Suffix | Angle | Accepted input bounds | Exact cases |
| --- | --- | --- | --- |
| `-deg` | `numerator / denominator` degrees | `abs(numerator) ≤ 360000`, `1 ≤ denominator ≤ 1000`, `abs(numerator) ≤ 360 × denominator` | Multiples of 30° or 45° within ±360° |
| `-pi` | `(numerator / denominator) × π` | `abs(numerator) ≤ 360000`, `1 ≤ denominator ≤ 180000`, `abs(numerator) ≤ 2 × denominator` | Multiples of π/6 or π/4 within ±2π |
| `-rad` | `numerator / denominator` radians | `abs(numerator) ≤ 360000`, `1 ≤ denominator ≤ 180000` | Zero only |

The rational input need not be reduced. In the permitted range, `15 1 sin-deg` and `1 12 sin-pi` return unsupported; nonzero bare rational radians also return unsupported. Tangent at an odd multiple of π/2 is undefined, including 90° and 270°; it is distinguished from an unsupported angle. The bounds limit intermediate arithmetic and are not a general angle-reduction promise beyond this profile.

## Execution and checks

The library implementation is Forth source using Forth Core words, rather than a Python lookup that supplies the answer. The execution paths tested so far are Gforth, 4thGraph `SourceCompiler` and `evaluate`, and generated Script replayed by pinned chain-gang. The [calculator](../../projects/workflow-examples/exact-trig/calculator.fth) and [independent caller](../../projects/workflow-examples/exact-trig/independent.fth) import the same library. The [tests](../../tests/test_exact_trig_library.py) construct Script wrappers that bind the claimed angle to the actual input, check the computed tuple and, when requiring a value, explicitly check status `1`. Those checks are wrapper behavior; the bare arithmetic word itself does not authenticate a transaction or authorize a spend.

There is currently no WASM trigonometric verifier or solver and no generated standalone trigonometric calculator artifact. The wheel and zipapp distribute Forth source for compilation; they are not calculator runtime packages. The tests do not establish live-network deployment or support for circuits or other compiler targets.

```sh
PYTHONPATH=src:. python -m unittest tests.test_exact_trig_library -v
```

The source can also be loaded directly by an installed Gforth; `.` prints the five stack cells in reverse order, so this prints `1 2 0 0 1`:

```sh
gforth "$PWD/src/fourthgraph/stdlib/math/exact-trig.fth" \
  -e '30 1 sin-deg . . . . . cr bye'
```
