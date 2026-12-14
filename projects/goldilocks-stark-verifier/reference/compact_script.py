"""Optional Script lowerings for the fixed running-sum packet."""

from fourthgraph.bsv.script import asm
from fourthgraph.verification.stark.proof import DIGEST
from fourthgraph.verification.stark.script import Script


class DeferredArithmetic(Script):
    def _before_reduction(self, limb):
        # This profile uses nonnegative dividends. Only bypass an immediate
        # field reduction inside another reduced sum or scalar product.
        node = self.graph.definitions.get(limb)
        if node and node.script == asm("OP_MOD") and node.args[1] == self.value(self.p):
            return node.args[0]
        return limb

    def add(self, a, b):
        return super().add(map(self._before_reduction, a), map(self._before_reduction, b))

    def scale(self, value, scalar):
        return super().scale(map(self._before_reduction, value), self._before_reduction(scalar))


class CompactParents(Script):
    def merkle(self, row, bits, root):
        current = self.fragment("stark-leaf-hash", row)
        for bit in bits:
            sibling = self.packet.take(DIGEST)
            current = self.fragment("compact-parent", sibling, current, bit)
        self.checks.append(self.op("OP_EQUAL", current, root))


class CompactScript(DeferredArithmetic, CompactParents):
    """Combine both independent lowerings."""


class ReuseRows(CompactScript):
    """Reuse the checked packet bytes when hashing an unchanged FRI sibling."""

    def __init__(self, profile, source):
        super().__init__(profile, source)
        self.rows = {}

    def decode(self, data, count):
        limbs = super().decode(data, count)
        self.rows[limbs] = data
        return limbs

    def encode(self, values):
        if values in self.rows:
            return self.rows[values]
        return super().encode(values)


class OpeningSum:
    """Evaluate a weighted difference with one reduction per output limb."""

    def __init__(self, script, form):
        self.script = script
        self.bias = form.bias
        # Graph sharing computes each complement once across all queries.
        self.weights = tuple((column, tuple(script.op("OP_SUB", script.p, w) if w != 0 else 0
                                            for w in weight)) for column, weight in form.weights)

    def evaluate(self, samples, *, scale, subtract):
        # Each limb is below p + 4*p^2. Even w=0 represented as p is safe.
        result = list(self.bias)
        for column, weight in self.weights:
            for i, limb in enumerate(weight):
                term = self.script.mul_base(limb, samples[column])
                result[i] = self.script.add_base(result[i], term)
        return tuple(map(self.script.mod, result))


class FusedOpenings(ReuseRows):
    def check_query(self, index, header, opened, final, transcript, weights, forms):
        sums = tuple(OpeningSum(self, form) for form in forms)
        super().check_query(index, header, opened, final, transcript, weights, sums)


class QueryProducts(FusedOpenings):
    """Carry nonnegative query intermediates into extension products."""

    def __init__(self, profile, source):
        super().__init__(profile, source)
        self._dividends = None

    def check_query(self, index, header, opened, final, transcript, weights, forms):
        # Leave the AIR, transcript challenges and shared weights outside this pass.
        self._dividends = {}
        try:
            super().check_query(index, header, opened, final, transcript, weights, forms)
        finally:
            self._dividends = None

    def mod(self, value):
        reduced = super().mod(value)
        if self._dividends is not None and type(value) is not int:
            self._dividends[reduced] = value
        return reduced

    def mul(self, left, right):
        # Only product inputs use the unreduced representatives. Script.mul
        # still reduces both outputs for encoding, subtraction and equality.
        if self._dividends is not None:
            left = tuple(self._dividends.get(x, x) for x in left)
            right = tuple(self._dividends.get(x, x) for x in right)
        return super().mul(left, right)
