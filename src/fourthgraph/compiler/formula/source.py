"""Read straight-line Forth formulas over bounded Script integers."""

# Keep the original formula imports available to existing callers.
from fourthgraph.compiler.formula.ir import (ARITHMETIC, GENESIS_NUM_BYTES, Formula, Origin, Step,
                                             check_formula_slot, cross_products, formula_output, magnitude_bits)
from fourthgraph.compiler.formula.lowering import FORMULA_PASSES, cached_integer, emit, validate_formula_passes
from fourthgraph.compiler.ranges import IntervalLimitError, Slot
from fourthgraph.compiler.source import identifier, named_token, required
from fourthgraph.compiler.wordsets import cell_literal


SYNTAX = ARITHMETIC | {"let", "int-from-bottom"}
LIMIT_ERROR = "formula integers may exceed the BSV Genesis ScriptNum limit"


def checked_slot(slot, token):
    try:
        return check_formula_slot(slot)
    except IntervalLimitError as error:
        raise token.error(LIMIT_ERROR) from error


def read_formula(tokens, at, ranges):
    entry = named_token(tokens, at, "formula name")
    effect = tokens.stack_effect()
    if (effect is None or effect.count("--") != 1
            or any(word not in ranges or ranges[word].base != "script-int" for word in effect if word != "--")):
        raise entry.error("expected a stack effect using declared script-int ranges")
    split = effect.index("--")
    inputs, outputs = effect[:split], effect[split + 1:]
    if not outputs:
        raise entry.error("a formula must return at least one integer")
    if required(tokens, entry, "'{:'").name != "{:":
        raise entry.error("expected '{:' before formula input names")
    locals_ = {}
    origins = []
    steps = [Step("input", checked_slot(ranges[kind].slot, entry)) for kind in inputs]
    for index in range(len(inputs)):
        local = named_token(tokens, entry, "formula input")
        if local.name in locals_ or local.name in SYNTAX:
            raise local.error(f"invalid or duplicate formula input {local.text!r}")
        locals_[local.name] = index
        origins.append([Origin.at(local)])
    if required(tokens, entry, "':}'").name != ":}":
        raise entry.error("formula input names must match the stack effect")
    stack = []
    unused = {}
    for token in tokens:
        name = token.name
        if name == ";":
            break
        if name == "let":
            local = named_token(tokens, token, "local name")
            if local.name in locals_ or local.name in SYNTAX or not stack:
                raise local.error("LET needs a stack value and a new local name")
            locals_[local.name] = stack.pop()
            origins[locals_[local.name]].append(Origin.at(local))
            unused[local.name] = local
            continue
        if name in locals_:
            stack.append(locals_[name])
            unused.pop(name, None)
            continue
        if name == "int-from-bottom":
            depth = required(tokens, token, "nonnegative stack index")
            kind = identifier(tokens, token, "cached integer range")
            if (not depth.text.isascii() or not depth.text.isdecimal() or len(depth.text) > 9
                    or kind not in ranges or ranges[kind].base != "script-int"):
                raise token.error("INT-FROM-BOTTOM requires a nonnegative stack index and a script-int range")
            step = Step(name, checked_slot(ranges[kind].slot, token), immediate=int(depth.text))
        elif name in ARITHMETIC:
            if len(stack) < 2:
                raise token.error(f"stack underflow at {token.text}")
            args = tuple(stack[-2:])
            del stack[-2:]
            slots = tuple(steps[index].bounds for index in args)
            try:
                bounds = formula_output(name, slots)
            except IntervalLimitError as error:
                raise token.error(LIMIT_ERROR) from error
            if bounds.bounds is None:
                raise token.error("the operation needs a proven finite range, including a positive divisor for INT-REM")
            step = Step(name, bounds, args)
        else:
            try:
                literal = cell_literal(token.text)
            except ValueError as error:
                raise token.error(str(error)) from error
            if literal is None:
                raise token.error(f"unknown formula word {token.text!r}")
            bounds = checked_slot(Slot("script-int", (literal.value, literal.value)), token)
            step = Step("literal", bounds, immediate=literal.value)
        stack.append(len(steps))
        steps.append(step)
        origins.append([Origin.at(token)])
    else:
        raise entry.error("unterminated formula")
    if unused:
        local = next(iter(unused.values()))
        raise local.error(f"unused formula local {local.text!r}")
    if len(stack) != len(outputs) or any(not steps[index].bounds.within(ranges[kind].slot)
                                         for index, kind in zip(stack, outputs)):
        raise entry.error("formula results do not fit the declared stack effect and ranges")
    return entry, Formula(len(inputs), tuple(steps), tuple(stack), tuple(map(tuple, origins)))
