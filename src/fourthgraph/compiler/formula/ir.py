"""Formula values, source provenance and integer range proofs."""

from collections import Counter
from dataclasses import dataclass, field, replace
from functools import cached_property

from fourthgraph.compiler.ranges import IntervalLimitError, Slot, check_interval_bits, primitive_outputs
from fourthgraph.compiler.wordsets import PRIMITIVES


POLYNOMIAL = {"int+", "int-", "int*"}
ARITHMETIC = POLYNOMIAL | {"int-rem"}
GENESIS_NUM_BYTES = 750_000
MAX_POLYNOMIAL_STEPS = 128
MAX_POLYNOMIAL_TERMS = 256
MAX_POLYNOMIAL_DEGREE = 16
MAX_POLYNOMIAL_COEFFICIENT_BITS = 4096
MAX_POLYNOMIAL_WORK = 16_384


def check_formula_slot(slot):
    check_interval_bits(slot.bounds, GENESIS_NUM_BYTES * 8 - 1)
    return slot


def formula_output(operation, args):
    slot, = primitive_outputs(PRIMITIVES[operation], args, max_bits=GENESIS_NUM_BYTES * 8 - 1)
    return slot


def _add_polynomial_term(terms, monomial, coefficient):
    coefficient += terms.get(monomial, 0)
    if len(monomial) > MAX_POLYNOMIAL_DEGREE or coefficient.bit_length() > MAX_POLYNOMIAL_COEFFICIENT_BITS:
        raise ValueError("polynomial equivalence limit exceeded")
    if coefficient:
        terms[monomial] = coefficient
        if len(terms) > MAX_POLYNOMIAL_TERMS:
            raise ValueError("polynomial equivalence limit exceeded")
    else:
        terms.pop(monomial, None)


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
                bounds = formula_output(step.operation, tuple(steps[arg].bounds for arg in args))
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
        inputs = check_formula_slot(Slot("script-int", (low, high)))
        steps = [replace(step, bounds=inputs) for step in self.steps[:self.input_count]]
        for step in self.steps[self.input_count:]:
            if step.args:
                bounds = formula_output(step.operation, tuple(steps[arg].bounds for arg in step.args))
                step = replace(step, bounds=bounds)
            steps.append(step)
        return replace(self, steps=tuple(steps))

    def lower(self, *, optimize=False, specialized=False, passes=None, trace=None):
        from fourthgraph.compiler.formula.lowering import lower_formula

        return lower_formula(self, optimize=optimize, specialized=specialized, passes=passes, trace=trace)


    @cached_property
    def polynomial_contract(self):
        """Declared stack contract for a closed polynomial over Script integers."""
        if any(step.operation not in POLYNOMIAL | {"input", "literal"}
               or step.bounds.kind != "script-int" or step.bounds.bounds is None for step in self.steps):
            raise ValueError("polynomial selection requires closed integer arithmetic with finite bounds")
        return (tuple(step.bounds for step in self.steps[:self.input_count]),
                tuple(self.steps[index].bounds for index in self.returns))

    @cached_property
    def polynomial_outputs(self):
        """Expand ordered returns over Z with input slots as independent variables."""
        self.polynomial_contract
        if len(self.steps) > MAX_POLYNOMIAL_STEPS:
            raise ValueError("polynomial equivalence limit exceeded")
        values = {index: {(index,): 1} for index in range(self.input_count)}
        remaining_work = MAX_POLYNOMIAL_WORK
        for index, step in self._inline_steps:
            terms = {}
            if step.operation == "literal":
                _add_polynomial_term(terms, (), step.immediate)
            else:
                left, right = (values[arg] for arg in step.args)
                if step.operation == "int*":
                    remaining_work -= len(left) * len(right)
                    if remaining_work < 0:
                        raise ValueError("polynomial equivalence limit exceeded")
                    for a, x in left.items():
                        for b, y in right.items():
                            _add_polynomial_term(terms, tuple(sorted(a + b)), x * y)
                else:
                    terms.update(left)
                    sign = -1 if step.operation == "int-" else 1
                    for monomial, coefficient in right.items():
                        _add_polynomial_term(terms, monomial, sign * coefficient)
            values[index] = terms
        return tuple(tuple(sorted(values[index].items())) for index in self.returns)


def magnitude_bits(steps):
    return max(bound.bit_length() for step in steps for bound in step.bounds.bounds)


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
        try:
            products = [formula_output("int*", tuple(steps[index].bounds for index in pair)) for pair in pairs]
            formula_output("int+", products)
        except IntervalLimitError:
            continue
        return pairs
    return None
