"""Track checked integer intervals and base stack types."""

from dataclasses import dataclass
import re

from fourthgraph.bsv.script import asm, number

from fourthgraph.compiler.wordsets import Literal, NUMERIC_RANGES, PRIMITIVES, Primitive, U32

NUMERIC_TYPES = NUMERIC_RANGES.keys() | {"script-int"}
PRIMITIVE_NAMES = {id(word): name for name, word in PRIMITIVES.items()}
ARITHMETIC = {"+", "u32+", "-", "*", "1+", "1-", "negate", "int+", "int-", "int*"}
# Signed-magnitude Script numbers up to four bytes fit every numeric operand limit.
PORTABLE_SCRIPT_INT = (1 << 31) - 1


@dataclass(frozen=True)
class Slot:
    kind: str
    bounds: tuple[int, int] | None

    @classmethod
    def of(cls, kind):
        return cls(kind, NUMERIC_RANGES.get(kind))

    @classmethod
    def literal(cls, value: Literal):
        bounds = (value.value, value.value) if isinstance(value.value, int) else None
        return cls(value.kind, bounds)

    def within(self, other):
        if self.kind != other.kind:
            return False
        if other.bounds is None:
            return True
        return (self.bounds is not None
                and other.bounds[0] <= self.bounds[0] <= self.bounds[1] <= other.bounds[1])

    def merge(self, other):
        if self.bounds is None or other.bounds is None:
            return Slot.of(self.kind)
        return Slot(self.kind, (min(self.bounds[0], other.bounds[0]), max(self.bounds[1], other.bounds[1])))

    def describe(self):
        if self.bounds is None or self.bounds == NUMERIC_RANGES.get(self.kind):
            return self.kind
        return f"{self.kind} [{self.bounds[0]}, {self.bounds[1] + 1})"


def script_num_checks(bounds):
    canonical = asm("OP_DUP OP_DUP OP_BIN2NUM OP_EQUALVERIFY")
    if bounds is None:
        return canonical
    lower, upper = bounds
    return canonical + asm("OP_DUP") + number(lower) + number(upper + 1) + asm("OP_WITHIN OP_VERIFY")


@dataclass(frozen=True)
class RangeType:
    name: str
    base: str
    lower: int
    upper: int

    @property
    def slot(self):
        return Slot(self.base, (self.lower, self.upper - 1))

    def check(self):
        def validate(value):
            if type(value) is not int or not self.lower <= value < self.upper:
                raise ValueError(f"value is out of range for {self.name}")
            return (value,)

        code = script_num_checks(self.slot.bounds)
        return Primitive((self.base,), (self.base,), code, validate, "explicit integer range check",
                         may_fail=True, checked_bounds=self.slot.bounds)


def range_bound(token):
    prefix = {"#": (10, r"[0-9]+"), "$": (16, r"[0-9a-fA-F]+"), "%": (2, r"[01]+")}
    marked = token[0] in prefix
    base, digits = prefix.get(token[0], (10, r"[0-9]+"))
    value = token[1:] if marked else token
    if not re.fullmatch("-?" + digits, value):
        raise ValueError("expected an integer range bound")
    return int(value, base)


class IntervalLimitError(ValueError):
    """An interval cannot fit the requested signed magnitude budget."""


def check_interval_bits(bounds, max_bits):
    if bounds is not None and any(bound.bit_length() > max_bits for bound in bounds):
        raise IntervalLimitError("integer interval exceeds its magnitude budget")


def _bounded_product(left, right, max_bits):
    # The magnitude uses either m+n-1 or m+n bits. Only the one-bit
    # boundary case needs exact multiplication to avoid false rejection.
    if left and right and left.bit_length() + right.bit_length() - 1 > max_bits:
        raise IntervalLimitError("integer interval exceeds its magnitude budget")
    result = left * right
    check_interval_bits((result,), max_bits)
    return result


def raw_interval(name, args, *, max_bits=None):
    if any(arg.bounds is None for arg in args):
        return None
    if name in {"1+", "1-", "negate"}:
        low, high = args[0].bounds
        if name == "negate":
            return -high, -low
        offset = 1 if name == "1+" else -1
        return low + offset, high + offset
    a, b = args[0].bounds
    c, d = args[1].bounds
    if name in {"+", "u32+", "int+"}:
        return a + c, b + d
    if name in {"-", "int-"}:
        return a - d, b - c
    if max_bits is None:
        corners = a * c, a * d, b * c, b * d
    else:
        corners = tuple(_bounded_product(left, right, max_bits) for left in (a, b) for right in (c, d))
    return min(corners), max(corners)


def remainder_is_identity(args):
    value, divisor = args
    if value.bounds is None or divisor.bounds is None:
        return False
    low, high = value.bounds
    minimum, maximum = divisor.bounds
    return -minimum < low <= high < minimum and 0 < minimum <= maximum <= PORTABLE_SCRIPT_INT


def primitive_outputs(word, args, *, max_bits=None):
    if max_bits is not None:
        for arg in args:
            check_interval_bits(arg.bounds, max_bits)
    gives = tuple(map(Slot.of, word.gives))
    name = PRIMITIVE_NAMES.get(id(word))
    if word.checked_bounds is not None:
        return (Slot(gives[0].kind, word.checked_bounds),)
    if word.comparison:
        return (Slot("cell", (-1, 0)),)
    if name in {"u32>cell", "cell>int"}:
        return (Slot(gives[0].kind, args[0].bounds),)
    if name == "cell>u32" and args[0].bounds is not None:
        lo, hi = args[0].bounds
        if 0 <= lo <= hi < U32:
            return (Slot("u32", (lo, hi)),)
    if name in ARITHMETIC:
        bounds = raw_interval(name, args, max_bits=max_bits)
        if max_bits is not None:
            check_interval_bits(bounds, max_bits)
        result = Slot(gives[0].kind, bounds)
        if result.within(gives[0]):
            return (result,)
    if name == "int-rem" and args[1].bounds is not None and args[1].bounds[0] > 0:
        value, divisor = args
        if remainder_is_identity(args):
            return (value,)
        limit = divisor.bounds[1] - 1
        if value.bounds is None:
            return (Slot("script-int", (-limit, limit)),)
        low, high = value.bounds
        return (Slot("script-int", (max(-limit, min(low, 0)), min(limit, max(high, 0)))),)
    return gives
