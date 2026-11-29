"""Apply an explicit formula plan and select the terminal Script schedule."""

from collections import Counter
from dataclasses import dataclass

from fourthgraph.bsv.script import asm, number

from fourthgraph.compiler.formula.ir import Formula, cross_products, magnitude_bits
from fourthgraph.compiler.formula.rewrites import snapshot, transform, validate_rules
from fourthgraph.compiler.script.graph import Graph
from fourthgraph.compiler.wordsets import PRIMITIVES


FORMULA_PASSES = ("rewrite", "share", "stack", "search")


def validate_formula_passes(passes):
    passes = tuple(passes)
    if len(set(passes)) != len(passes) or set(passes).difference(FORMULA_PASSES):
        raise ValueError(f"unknown or repeated formula pass in {passes!r}")
    if "search" in passes and "stack" not in passes:
        raise ValueError("formula search requires stack scheduling")
    return tuple(name for name in FORMULA_PASSES if name in passes)


@dataclass(frozen=True)
class FormulaBuild:
    formula: Formula
    code: bytes
    report: dict
    snapshots: list[dict] | None
    stack_plan: dict | None


def compile_formula(formula, *, optimize=False, passes=None, rules=(), trace=False):
    """Rewrite the bounded IR, then emit Script with optional source and stack traces."""
    diagnostics = []
    snapshots = [snapshot(formula)] if trace else None
    for rule in validate_rules(rules):
        formula = transform(formula, rule, diagnostics=diagnostics)
        if snapshots is not None:
            snapshots.append(snapshot(formula))
    stack_plan = {} if trace else None
    code, report = lower_formula(formula, optimize=optimize, passes=passes, trace=stack_plan)
    if diagnostics:
        report["ordered_rules"] = diagnostics
    return FormulaBuild(formula, code, report, snapshots, stack_plan)


def lower_formula(formula, *, optimize=False, specialized=False, passes=None, trace=None):
    args = formula.input_count, formula.steps, formula.returns
    if passes is not None:
        if optimize or specialized:
            raise ValueError("explicit formula passes cannot be combined with automatic selection or specialization")
        passes = validate_formula_passes(passes)
        code, rules = emit(*args, rewrite="rewrite" in passes, share="share" in passes,
                           stack="stack" in passes, search="search" in passes, trace=trace)
        return code, {
            "passes": passes, "script_bytes": len(code), "rewrites": rules,
            "max_magnitude_bits": magnitude_bits(formula.steps),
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
        "rewrites": rules, "max_magnitude_bits": magnitude_bits(formula.steps),
    }


def cached_integer(depth):
    decrement = asm("OP_1SUB") if depth == 0 else number(depth + 1) + asm("OP_SUB")
    return asm("OP_DEPTH") + decrement + asm("OP_PICK")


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
