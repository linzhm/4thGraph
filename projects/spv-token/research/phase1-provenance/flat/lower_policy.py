"""Lower the reviewed, straight-line 4thGraph lock IR to gnark. Run --write or --check."""
import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.compiler.lowering import compile_word
from fourthgraph.compiler.source import SourceCompiler
from fourthgraph.compiler.wordsets import Literal, NUMERIC_RANGES, PRIMITIVES, Primitive

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "forth/policy.fth"
GO = HERE / "policy.go"
# Only the calling convention is supplied here. All operators, shuffles,
# checks and the result register come from the compiler's lock IR.
ABI = {
    "approved-coupon": ("checkCoupon", ("actual", "slot", "anchor")),
    "mint": ("checkMint", ("cap", "qty", "rev")),
    "transfer-two": ("checkTransferTwo", ("a", "b", "c", "d", "ra", "rb", "rc", "rd")),
    "transfer-one": ("checkTransferOne", ("a", "c", "d", "ra", "rc", "rd")),
}


@dataclass
class Value:
    expr: str
    bounds: tuple[int, int] | None


def lower(frontend, name, go_name, args):
    word = frontend.words[name]
    if word.lock is None or word.gives != ("cell",) or len(word.lock.returns) != 1:
        raise ValueError(f"{name} must be a predicate lock")
    code = []
    registers = {}
    parameters = ["api frontend.API"]
    trace = []
    for i, (arg, kind) in enumerate(zip(args, word.takes, strict=True)):
        if kind == "bytes":
            parameters.append(f"{arg} []frontend.Variable")
            code.append(f"for _, b := range {arg} {{\n\t\tapi.ToBinary(b, 8)\n\t}}")
            registers[i] = Value(arg, None)
        else:
            bounds = frontend.ranges[kind].slot.bounds if kind in frontend.ranges else NUMERIC_RANGES[kind]
            low, high = bounds
            if low not in (0, 1) or high + 1 != 1 << high.bit_length() or high.bit_length() > 64:
                raise ValueError(f"unsupported entry range {bounds}")
            parameters.append(f"{arg} frontend.Variable")
            code.append(f"api.ToBinary({arg}, {high.bit_length()})")
            if low:
                code.append(f"api.AssertIsDifferent({arg}, 0)")
            registers[i] = Value(arg, bounds)
        trace.append(("input", i, kind, registers[i].bounds))

    for step in word.lock.steps:
        node = step.node
        op = step.source.text.casefold()
        values = [registers[i] for i in step.args]
        names = [v.expr for v in values]
        result = None
        expr = None
        bounds = None
        if isinstance(node, Literal):
            if type(node.value) is not int or not -(1 << 62) <= node.value < 1 << 62:
                raise ValueError("unsupported literal")
            op = "literal"
            result = Value(str(node.value), (node.value, node.value))
        elif not isinstance(node, Primitive):
            raise ValueError("unsupported compound lock instruction")
        elif op == "check-range" and node.checked_bounds == (0, 0):
            code.append(f"api.AssertIsEqual({names[0]}, 0)")
            result = Value("0", (0, 0))
        elif PRIMITIVES.get(op) is not node:
            raise ValueError(f"unsupported or rebound primitive {op}")
        elif op == "bytes-check-size":
            length = values[1].bounds
            if length is None or length[0] != length[1]:
                raise ValueError("byte width must be a compile-time constant")
            code.append(f'if len({names[0]}) != {length[0]} {{\n\t\treturn fmt.Errorf("Forth byte width must be {length[0]}")\n\t}}')
            result = values[0]
        elif op == "bytes=":
            expr = f"forthEqualBytes(api, {names[0]}, {names[1]})"
            bounds = (-1, 0)
        elif op in ("int+", "int-"):
            (a, b), (c, d) = [v.bounds for v in values]
            bounds = (a+c, b+d) if op == "int+" else (a-d, b-c)
            operation = "Add" if op == "int+" else "Sub"
            expr = f"api.{operation}({names[0]}, {names[1]})"
        elif op in ("u32>cell", "cell>int", "cell>u32"):
            if op == "cell>u32" and not 0 <= values[0].bounds[0] <= values[0].bounds[1] < 2**32:
                raise ValueError("narrowing cell would wrap")
            result = values[0]
        elif op == "max":
            (a, b), (c, d) = [v.bounds for v in values]
            bounds = (max(a, c), max(b, d))
            width = max(b, d).bit_length()
            if min(a, c) < 0 or not 1 <= width <= 62:
                raise ValueError("maximum requires bounded nonnegative cells")
            select = f"api.ToBinary(api.Add(api.Sub({names[0]}, {names[1]}), {1 << width}), {width+1})[{width}]"
            expr = f"api.Select({select}, {names[0]}, {names[1]})"
        elif op == "1+":
            a, b = values[0].bounds
            if b + 1 >= 2**63:
                raise ValueError("Forth cell may wrap")
            expr, bounds = f"api.Add({names[0]}, 1)", (a+1, b+1)
        elif op in ("=", "0="):
            difference = names[0] if op == "0=" else f"api.Sub({names[0]}, {names[1]})"
            expr, bounds = f"api.Neg(api.IsZero({difference}))", (-1, 0)
        elif op == "op_verify":
            code.append(f"api.AssertIsDifferent({names[0]}, 0)")
        else:
            raise ValueError(f"unsupported Forth instruction {op}")

        if expr is not None:
            target = f"r{step.results[0]}"
            code.append(f"{target} := {expr}")
            result = Value(target, bounds)
        if result is not None:
            if result.bounds and max(abs(v) for v in result.bounds).bit_length() >= 100:
                raise ValueError("arithmetic may alias in the field")
            destination, = step.results
            registers[destination] = result
        elif step.results:
            raise ValueError("unhandled result registers")
        trace.append((op, step.args, step.results, getattr(node, "value", None),
                      getattr(node, "checked_bounds", None), result.bounds if result else None))

    target = registers[word.lock.returns[0]].expr
    code.append(f"api.AssertIsDifferent({target}, 0)")
    code.append("return nil")
    script = compile_word(word, "stack", spend_entry=True).script
    ir = json.dumps([trace, word.lock.returns], separators=(",", ":")).encode()
    description = (f"// {name}: typed IR SHA256 {sha256(ir).hexdigest()}\n"
                   f"// Compiled Script SHA256 {sha256(script).hexdigest()} ({len(script)} bytes).")
    code.insert(0, 'if api.Compiler().FieldBitLen() <= 101 {\n\t\treturn fmt.Errorf("field too small for Forth lowering")\n\t}')
    signature = f"func {go_name}({', '.join(parameters)}) error"
    return description + "\n" + signature + " {\n\t" + "\n\t".join(code) + "\n}\n"


def build():
    raw = SOURCE.read_bytes()
    frontend = SourceCompiler(raw.decode(), source_path=SOURCE)
    funcs = [lower(frontend, name, *contract) for name, contract in ABI.items()]
    return """// Code generated by lower_policy.py from 4thGraph lock IR. DO NOT EDIT.
// Forth source SHA256 %s
package main

import (
    "fmt"

    "github.com/consensys/gnark/frontend"
)

// Both operands are fixed-length arrays inside this circuit shape. The numeric
// return is the Forth flag (-1 or 0); each entry also enforces byte range.
func forthEqualBytes(api frontend.API, a, b []frontend.Variable) frontend.Variable {
    if len(a) != len(b) {
        return 0
    }
    var equal frontend.Variable = 1
    for i := range a {
        equal = api.Mul(equal, api.IsZero(api.Sub(a[i], b[i])))
    }
    return api.Neg(equal)
}

""".replace("    ", "\t") % sha256(raw).hexdigest() + "\n".join(funcs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    option = parser.add_mutually_exclusive_group(required=True)
    option.add_argument("--write", action="store_true")
    option.add_argument("--check", action="store_true")
    args = parser.parse_args()
    output = build()
    if args.write:
        GO.write_text(output)
    elif GO.read_text() != output:
        raise SystemExit("policy.go differs from the 4thGraph lowering")
    print(f"{sha256(output.encode()).hexdigest()}  policy.go")
