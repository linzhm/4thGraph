"""Enumerate bounded formula rewrite plans in breadth-first order."""

# Re-export the original rule API for callers that use it with enumeration.
from fourthgraph.compiler.formula.rewrites import (
    MAX_DEPTH, RULES, factored_product, redundant_remainder, snapshot, transform, validate_rules,
)
from fourthgraph.compiler.script.graph import ResidueBlock


def select_polynomial_formula(graph, candidates, inline):
    """Trial equivalent typed polynomials at a call site and keep the shortest expansion.

    Independently check ordered integer polynomials before trying the caller's
    arithmetic lowering. All variants use that same lowering and modulus.
    """
    candidates = tuple(candidates)
    formulas = dict(candidates)
    if len(formulas) != len(candidates):
        raise ValueError("polynomial candidates must have distinct names")
    contracts = {formula.polynomial_contract for formula in formulas.values()}
    if len(contracts) != 1:
        raise ValueError("polynomial candidates must have the same typed stack contract")
    if len({formula.polynomial_outputs for formula in formulas.values()}) != 1:
        raise ValueError("polynomial candidates must compute identical ordered outputs")
    # Polynomial candidates never use a remainder inside the active block.
    target = graph.graph if isinstance(graph, ResidueBlock) else graph
    return target.select_expansion(formulas, lambda name, trial: inline(formulas[name], trial))



def enumerate_orders(formula, depth=MAX_DEPTH):
    """Breadth first; all states here have the same fixture, facts, allowed suffix and terminal."""
    if type(depth) is not int or not 0 <= depth <= MAX_DEPTH:
        raise ValueError("invalid ordered search depth")
    queue = [((), formula)]
    seen = {(formula, formula.origins, depth)}
    for plan, state in queue:
        yield plan
        if len(plan) == depth:
            continue
        for rule in RULES:
            candidate = transform(state, rule)
            if (candidate, candidate.origins) == (state, state.origins):
                continue
            key = candidate, candidate.origins, depth-len(plan)-1
            if key not in seen:
                seen.add(key)
                queue.append((plan+(rule,), candidate))
