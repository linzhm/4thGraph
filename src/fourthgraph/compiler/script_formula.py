"""Compile straight-line Forth formulas over bounded Script integers."""

from collections import Counter
from dataclasses import dataclass, field, replace
from functools import cached_property

from fourthgraph.bsv.script import asm, number

from .source import identifier, named_token, required
from .ranges import Slot, primitive_outputs
from .stack_schedule import Graph, ResidueBlock
from .wordsets import PRIMITIVES, cell_literal

POLYNOMIAL = {"int+", "int-", "int*"}
ARITHMETIC = POLYNOMIAL | {"int-rem"}
SYNTAX = ARITHMETIC | {"let", "int-from-bottom"}
GENESIS_NUM_BYTES = 750_000
FORMULA_PASSES = ("rewrite", "share", "stack", "search")


def validate_formula_passes(passes):
    passes = tuple(passes)
    if len(set(passes)) != len(passes) or set(passes).difference(FORMULA_PASSES):
        raise ValueError(f"unknown or repeated formula pass in {passes!r}")
    if "search" in passes and "stack" not in passes:
        raise ValueError("formula search requires stack scheduling")
    return tuple(name for name in FORMULA_PASSES if name in passes)


@dataclass(frozen=True)
class Step:
    operation: str
    bounds: Slot
    args: tuple[int, ...] = ()
    immediate: int | None = None


@dataclass(frozen=True)
class Origin:
    word: str
    line: int
    column: int
    module: str | None

    @classmethod
    def at(cls, token):
        return cls(token.text, token.line, token.column, token.module)


@dataclass(frozen=True)
class Formula:
    input_count: int
    steps: tuple[Step, ...]
    returns: tuple[int, ...]
    origins: tuple[tuple[Origin, ...], ...] = field(default=(), compare=False, repr=False)

    @cached_property
    def _inline_steps(self):
        if any(step.operation == "int-from-bottom" for step in self.steps):
            raise ValueError("inlining requires a formula without stack-relative inputs")
        live = set(self.returns)
        ordered = []
        for index in reversed(range(self.input_count, len(self.steps))):
            if index in live:
                step = self.steps[index]
                live.update(step.args)
                ordered.append((index, step))
        return tuple(reversed(ordered))

    def inline(self, operands, lower):
        """Instantiate a closed formula in a caller's arithmetic graph.

        The caller supplies operands that satisfy the declared intervals and
        preserves their stack representation in its arithmetic lowering.
        """
        operands = tuple(operands)
        if len(operands) != self.input_count:
            raise ValueError("formula operand count does not match its stack effect")
        for step, value in zip(self.steps[:self.input_count], operands, strict=True):
            if type(value) is int and not step.bounds.bounds[0] <= value <= step.bounds.bounds[1]:
                raise ValueError("formula constant is outside its input interval")
        values = dict(enumerate(operands))
        for index, step in self._inline_steps:
            if step.operation == "literal":
                values[index] = step.immediate
            else:
                values[index] = lower(step.operation, *(values[arg] for arg in step.args))
        return tuple(values[index] for index in self.returns)

    def bind_input(self, index, value):
        """Substitute a proven constant and remove its runtime stack slot."""
        if not 0 <= index < self.input_count:
            raise ValueError("formula input index is out of range")
        low, high = self.steps[index].bounds.bounds
        if not low <= value <= high:
            raise ValueError("constant is outside the formula input range")
        inputs = self.input_count - 1
        steps = [step for offset, step in enumerate(self.steps[:self.input_count]) if offset != index]
        slots = list(range(self.input_count))
        slots[index:] = [inputs, *range(index, inputs)]
        steps.append(Step("literal", Slot("script-int", (value, value)), immediate=value))
        for step in self.steps[self.input_count:]:
            args = tuple(slots[arg] for arg in step.args)
            if args:
                bounds, = primitive_outputs(PRIMITIVES[step.operation], tuple(steps[arg].bounds for arg in args))
                step = Step(step.operation, bounds, args)
            slots.append(len(steps))
            steps.append(step)
        origins = self.origins
        if origins:
            origins = (*origins[:index], *origins[index+1:self.input_count], origins[index],
                       *origins[self.input_count:])
        return Formula(inputs, tuple(steps), tuple(slots[index] for index in self.returns), origins)

    def with_polynomial_input_interval(self, low, high):
        """Recompute bounds for inlining with a caller-proven input interval."""
        if type(low) is not int or type(high) is not int or low > high:
            raise ValueError("expected a finite polynomial input interval")
        self.polynomial_contract
        inputs = Slot("script-int", (low, high))
        steps = [replace(step, bounds=inputs) for step in self.steps[:self.input_count]]
        for step in self.steps[self.input_count:]:
            if step.args:
                bounds, = primitive_outputs(PRIMITIVES[step.operation], tuple(steps[arg].bounds for arg in step.args))
                step = replace(step, bounds=bounds)
            steps.append(step)
        if magnitude_bits(steps) >= GENESIS_NUM_BYTES * 8:
            raise ValueError("polynomial operands exceed the Script integer bound")
        return replace(self, steps=tuple(steps))

    def lower(self, *, optimize=False, specialized=False, passes=None, trace=None):
        args = self.input_count, self.steps, self.returns
        if passes is not None:
            if optimize or specialized:
                raise ValueError("explicit formula passes cannot be combined with automatic selection or specialization")
            passes = validate_formula_passes(passes)
            code, rules = emit(*args, rewrite="rewrite" in passes, share="share" in passes,
                               stack="stack" in passes, search="search" in passes, trace=trace)
            return code, {
                "passes": passes, "script_bytes": len(code), "rewrites": rules,
                "max_magnitude_bits": magnitude_bits(self.steps),
            }
        plans = {"baseline": {}}
        if optimize:
            plans["schedule"] = {"share": True, "stack": True, "search": True}
            plans["rewrite-and-schedule"] = {**plans["schedule"], "rewrite": True, "specialized": specialized}
        candidates = {name: emit(*args, **options, trace=None if optimize else trace)
                      for name, options in plans.items()}
        selected = min(candidates, key=lambda name: len(candidates[name][0]))
        code, rules = candidates[selected]
        if optimize and trace is not None:
            traced, _ = emit(*args, **plans[selected], trace=trace)
            if traced != code:
                raise AssertionError("traced formula does not reproduce the selected Script")
        return code, {
            "selected": selected, "candidates": {name: len(result[0]) for name, result in candidates.items()},
            "rewrites": rules, "max_magnitude_bits": magnitude_bits(self.steps),
        }


    @cached_property
    def polynomial_contract(self):
        """Declared stack contract for a closed polynomial over Script integers."""
        if any(step.operation not in POLYNOMIAL | {"input", "literal"}
               or step.bounds.kind != "script-int" or step.bounds.bounds is None for step in self.steps):
            raise ValueError("polynomial selection requires closed integer arithmetic with finite bounds")
        return (tuple(step.bounds for step in self.steps[:self.input_count]),
                tuple(self.steps[index].bounds for index in self.returns))


def select_polynomial_formula(graph, candidates, inline):
    """Trial equivalent typed polynomials at a call site and keep the shortest expansion.

    Supply variants of one formula from proven IR rewrites. Every variant
    uses the caller's arithmetic lowering, including the same modulus.
    """
    formulas = dict(candidates)
    contracts = {formula.polynomial_contract for formula in formulas.values()}
    if len(contracts) != 1:
        raise ValueError("polynomial candidates must have the same typed stack contract")
    # Polynomial candidates never use a remainder inside the active block.
    target = graph.graph if isinstance(graph, ResidueBlock) else graph
    return target.select_expansion(formulas, lambda name, trial: inline(formulas[name], trial))


def magnitude_bits(steps):
    return max(abs(bound).bit_length() for step in steps for bound in step.bounds.bounds)


def cached_integer(depth):
    decrement = asm("OP_1SUB") if depth == 0 else number(depth + 1) + asm("OP_SUB")
    return asm("OP_DEPTH") + decrement + asm("OP_PICK")


def cross_products(step, steps):
    """Recognize (a+b)*(c+d)-a*c-b*d, including either diagonal pairing."""
    if step.operation != "int-":
        return None
    first_difference, second_term = (steps[index] for index in step.args)
    if first_difference.operation != "int-" or second_term.operation != "int*":
        return None
    product, first_term = (steps[index] for index in first_difference.args)
    if product.operation != "int*" or first_term.operation != "int*":
        return None
    left, right = (steps[index] for index in product.args)
    if left.operation != "int+" or right.operation != "int+":
        return None
    a, b = left.args
    c, d = right.args
    terms = Counter(tuple(sorted(term.args)) for term in (first_term, second_term))
    for c, d in ((c, d), (d, c)):
        if terms != Counter((tuple(sorted((a, c))), tuple(sorted((b, d))))):
            continue
        pairs = ((a, d), (b, c))
        products = [primitive_outputs(PRIMITIVES["int*"], tuple(steps[index].bounds for index in pair))[0]
                    for pair in pairs]
        result, = primitive_outputs(PRIMITIVES["int+"], products)
        if all(abs(bound).bit_length() < GENESIS_NUM_BYTES * 8
               for slot in (*products, result) for bound in slot.bounds):
            return pairs
    return None


def emit(input_count, steps, returns, *, rewrite=False, share=False, stack=False, search=False,
         specialized=False, trace=None):
    graph = Graph(input_count, share=share)
    values = list(graph.inputs)
    rules = Counter()
    expansions = []

    def product(a, b):
        for constant, other in ((a, b), (b, a)):
            step = steps[constant]
            if specialized and step.operation == "literal" and step.immediate == 1:
                rules["multiply-by-one"] += 1
                return values[other]
        return graph.define(PRIMITIVES["int*"].code, (values[a], values[b]))

    for index, step in enumerate(steps[input_count:], start=input_count):
        args = tuple(values[arg] for arg in step.args)
        if step.operation == "literal":
            code = number(step.immediate)
        elif step.operation == "int-from-bottom":
            code = cached_integer(step.immediate)
        else:
            code = PRIMITIVES[step.operation].code
            left, right = (steps[index] for index in step.args)
            pairs = cross_products(step, steps) if rewrite else None
            if pairs:
                code = PRIMITIVES["int+"].code
                args = tuple(product(a, b) for a, b in pairs)
                rules["expand-cross-products"] += 1
                if trace is not None:
                    expansions.append({"formula_step": index, "intermediates": [value.slot for value in args]})
            elif rewrite and step.operation == "int*" and any(
                    part.operation == "literal" and part.immediate == 2 for part in (left, right)):
                code = asm("OP_DUP OP_ADD")
                args = (args[1] if left.operation == "literal" and left.immediate == 2 else args[0],)
                rules["multiply-by-two-as-addition"] += 1
            elif specialized and step.operation == "int*":
                values.append(product(*step.args))
                continue
            elif rewrite and step.operation == "int-rem" and right.operation == "int-from-bottom":
                code = cached_integer(right.immediate) + code
                args = (args[0],)
                rules["fuse-cached-divisor-load"] += 1
            elif rewrite and step.operation == "int-rem":
                value = graph.remainder(*args, reuse=True)
                if value == args[0]:
                    rules["reuse-same-divisor-remainder"] += 1
                values.append(value)
                continue
        values.append(graph.define(code, args))
    outputs = tuple(values[result] for result in returns)
    code = (graph.search_order(outputs, trace=trace) if search
            else graph.emit(outputs, last_use=stack, compact=stack, trace=trace))
    if trace is not None:
        trace.update(formula_slots=[value.slot for value in values], cross_product_expansions=expansions)
    return code, dict(rules)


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
    steps = [Step("input", ranges[kind].slot) for kind in inputs]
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
            step = Step(name, ranges[kind].slot, immediate=int(depth.text))
        elif name in ARITHMETIC:
            if len(stack) < 2:
                raise token.error(f"stack underflow at {token.text}")
            args = tuple(stack[-2:])
            del stack[-2:]
            slots = tuple(steps[index].bounds for index in args)
            bounds, = primitive_outputs(PRIMITIVES[name], slots)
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
            step = Step("literal", Slot("script-int", (literal.value, literal.value)), immediate=literal.value)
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
    if magnitude_bits(steps) >= GENESIS_NUM_BYTES * 8:
        raise entry.error("formula integers may exceed the BSV Genesis ScriptNum limit")
    return entry, Formula(len(inputs), tuple(steps), tuple(stack), tuple(map(tuple, origins)))
