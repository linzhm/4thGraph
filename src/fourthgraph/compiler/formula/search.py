"""Enumerate bounded formula rewrite plans in breadth-first order."""

# Re-export the original rule API for callers that use it with enumeration.
from fourthgraph.compiler.formula.rewrites import (
    MAX_DEPTH, RULES, factored_product, redundant_remainder, snapshot, transform, validate_rules,
)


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
