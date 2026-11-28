"""Two independent Fq computations using non-overlapping digits of a Script number."""

from dataclasses import dataclass

from compiler import Program, Value
from field import Q


# One product and the sum of two cross products of canonical Fq elements fit.
BASE = 1 << 768
assert 2 * (Q - 1) ** 2 < BASE


@dataclass(frozen=True)
class Word:
    value: Value | int
    bound: int  # Inclusive upper bound on either digit.


class PackedField:
    def __init__(self):
        self.program = Program(reuse_subexpressions=True)

    def input(self):
        raw = self.program._emit("INPUT")
        self.program.inputs.append(raw)
        return raw

    def word(self, value):
        if isinstance(value, Word):
            return value
        scalar = value % Q
        return Word((BASE + 1) * scalar, scalar)

    def digits(self, x):
        value = self.word(x).value
        if isinstance(value, int):
            return value % BASE, value // BASE
        return self.program._emit("MOD", value, BASE), self.program.divide(value, BASE)

    def join(self, lo, hi, bound):
        return Word(self.program.add(lo, self.program.mul(hi, BASE)), bound)

    def reduce(self, x):
        x = self.word(x)
        if x.bound < Q:
            return x
        lo, hi = self.digits(x)
        return self.join(self.program.reduce(lo), self.program.reduce(hi), Q - 1)

    def add(self, a, b):
        a, b = self.word(a), self.word(b)
        if a.bound + b.bound >= BASE:
            a, b = self.reduce(a), self.reduce(b)
        return Word(self.program.add(a.value, b.value), a.bound + b.bound)

    def sub(self, a, b):
        a, b = self.word(a), self.word(b)
        if a == b:
            return self.word(0)
        b = self.reduce(b)
        if a.bound + Q >= BASE:
            a = self.reduce(a)
        # Add Q in each digit, so neither digit borrows from its neighbour.
        biased = self.program.add(a.value, (BASE + 1) * Q)
        return Word(self.program.sub(biased, b.value), a.bound + Q)

    def mul(self, a, b):
        if isinstance(a, int):
            a, b = b, a
        if isinstance(b, int) and 0 <= b <= 16:
            a = self.word(a)
            if a.bound * b >= BASE:
                a = self.reduce(a)
            return Word(self.program.mul(a.value, b), a.bound * b)
        a, b = self.word(a), self.word(b)
        if 2 * a.bound * b.bound >= BASE:
            a, b = self.reduce(a), self.reduce(b)
        product = self.program.mul(a.value, b.value)
        if isinstance(product, int):
            lo, hi = product % BASE, product // BASE**2
        else:
            lo = self.program._emit("MOD", product, BASE)
            hi = self.program.divide(product, BASE**2)
        # Digits 0 and 2 are a0*b0 and a1*b1. Digit 1 contains only cross terms.
        return self.join(lo, hi, a.bound * b.bound)

    def nonzero(self, x):
        lo, hi = self.digits(self.reduce(x))
        return self.join(self.program.nonzero(lo), self.program.nonzero(hi), 1)

    def require(self, x):
        for digit in self.digits(self.reduce(x)):
            self.program.require(digit)

    def zero(self, x):
        low, high = self.digits(x)
        self.program.zero(low)
        self.program.zero(high)

    def select(self, condition, yes, no):
        if yes == no:
            return yes
        yes, no = self.word(yes), self.word(no)
        c0, c1 = self.digits(condition)
        y0, y1 = self.digits(yes)
        n0, n1 = self.digits(no)
        return self.join(self.program.select(c0, y0, n0), self.program.select(c1, y1, n1), max(yes.bound, no.bound))
