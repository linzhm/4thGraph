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
