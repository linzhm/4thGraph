"""Build and schedule straight-line graphs of total Script operations."""

from collections import ChainMap
from dataclasses import dataclass
from heapq import nsmallest

from fourthgraph.bsv.script import asm, number

from fourthgraph.compiler.script.layout import COMMUTATIVE, VERIFY, Layout, emit_layout, emit_steps, use_counts


NUMERIC_BOOLEANS = frozenset(map(asm, ("OP_BOOLAND", "OP_BOOLOR")))
NONZERO = asm("OP_0NOTEQUAL")
REMAINDER = asm("OP_MOD")
POLYNOMIAL_ARITIES = {asm(name): arity for name, arity in (
    ("OP_ADD", 2), ("OP_SUB", 2), ("OP_MUL", 2), ("OP_NEGATE", 1), ("OP_2MUL", 1),
)}


@dataclass(frozen=True)
class Value:
    slot: int


@dataclass(frozen=True)
class Definition:
    script: bytes
    args: tuple[Value, ...]


@dataclass(frozen=True)
class PacketSlice:
    offset: int
    width: int
    decode: bytes
    chronicle: bool

    def emit(self, position=0, *, keep_tail=False):
        skip = self.offset - position
        width = number(self.width)
        if not keep_tail and self.chronicle:
            read = number(skip) + width + asm("OP_SUBSTR") if skip else width + asm("OP_LEFT")
        else:
            prefix = number(skip) + asm("OP_SPLIT OP_NIP") if skip else b""
            read = prefix + width + asm("OP_SPLIT OP_SWAP" if keep_tail else "OP_SPLIT OP_DROP")
        return read + self.decode


class Graph:
    """Inputs are ordered from bottom to top. Each operation returns one value."""

    def __init__(self, input_count, *, share=True, compact_booleans=False):
        self.inputs = tuple(Value(i) for i in range(input_count))
        self._first_slot = input_count
        self.definitions = {}
        self.common = {}
        self.packet_reads = {}
        self.share = share
        self.compact_booleans = compact_booleans
        self.commutative = COMMUTATIVE | NUMERIC_BOOLEANS if compact_booleans else COMMUTATIVE

    def _numeric_operand(self, value):
        origin = self.definitions.get(value)
        if origin is not None and origin.script == NONZERO and len(origin.args) == 1:
            return origin.args[0]
        return value

    def define(self, script, args=(), *, kind=None):
        if not script and len(args) == 1:
            # A representation-preserving conversion leaves the same stack slot.
            return args[0]
        if self.compact_booleans and script in NUMERIC_BOOLEANS:
            # Both operations read Script numbers and already normalize their
            # result. Preserve any separate uses of the canonical flag.
            args = tuple(map(self._numeric_operand, args))
        node = Definition(script, tuple(args))
        key = kind, node
        if self.share and key in self.common:
            return self.common[key]
        value = Value(self._first_slot + len(self.definitions))
        self.definitions[value] = node
        self.common[key] = value
        return value

    def integer(self, value):
        return self.define(number(value))

    def packet_slice(self, packet, offset, width, *, decode=b"", chronicle=False):
        """Read a fixed slice of a size-checked packet.

        The decoder consumes that slice alone and returns one value.
        """
        if offset < 0 or width <= 0:
            raise ValueError("a packet slice requires a nonnegative offset and a positive width")
        read = PacketSlice(offset, width, decode, chronicle)
        value = self.define(read.emit(), (packet,), kind=read)
        self.packet_reads[value] = read
        return value

    def remainder(self, dividend, divisor, *, reuse=False):
        if reuse:
            previous = self.definitions.get(dividend)
            if previous is not None and previous.script == REMAINDER and previous.args[1:] == (divisor,):
                return dividend
        return self.define(REMAINDER, (dividend, divisor))

    def residue_block(self, modulus):
        """Lower a bounded polynomial that exposes outputs only modulo a positive integer."""
        return ResidueBlock(self, modulus)

    def select_expansion(self, alternatives, lower):
        """Append the cheapest equivalent straight-line expansion at this call site.

        Each alternative must obey the caller's semantic and range checks.
        Builders may define values on their trial graph and return Values or
        integer constants. Existing shared nodes act as inputs to the local
        stack estimate, which does not predict the complete program size.
        """
        candidates = []
        for alternative in alternatives:
            trial = Graph(0, share=self.share, compact_booleans=self.compact_booleans)
            trial._first_slot = self._first_slot + len(self.definitions)
            trial.common = ChainMap({}, self.common)
            outputs = tuple(lower(alternative, trial))
            candidates.append((trial._expansion_size(outputs), alternative, trial, outputs))
        _, selected, trial, outputs = min(candidates, key=lambda candidate: candidate[0])
        self.definitions.update(trial.definitions)
        self.common.update(trial.common.maps[0])
        self.packet_reads.update(trial.packet_reads)
        return selected, outputs

    def _expansion_size(self, outputs):
        constants = sum(len(number(value)) for value in outputs if type(value) is int)
        returns = tuple(value for value in outputs if type(value) is not int)
        definitions, needed = self._live_subgraph(returns)
        inputs = sorted(needed.difference(self.definitions), key=lambda value: value.slot)
        return constants + len(emit_steps(inputs, definition_steps(definitions), returns, compact=True,
                                          commutative=self.commutative))

    def _live_subgraph(self, returns):
        needed = set(returns)
        definitions = []
        for value, node in reversed(self.definitions.items()):
            if value in needed:
                needed.update(node.args)
                definitions.append((value, node))
        definitions.reverse()
        return definitions, needed

    def live_definitions(self, returns):
        return self._live_subgraph(returns)[0]

    def emit(self, returns, *, last_use=True, compact=False, trace=None):
        return emit_order(self, self.live_definitions(returns), returns, last_use=last_use, compact=compact, trace=trace)

    def emit_assertions(self, checks, *, compact=False, reorder=False, optimize=False):
        return emit_assertions(self, checks, compact=compact, reorder=reorder, optimize=optimize)

    def search_order(self, returns, *, width=96, trace=None):
        return search_order(self, returns, width=width, trace=trace)


class ResidueBlock:
    """Defer same-modulus remainders in a polynomial over Script integers.

    The caller bounds the unreduced intermediates and reduces the results on
    the parent graph before exposing them. Signed representatives may change.
    """

    def __init__(self, graph, modulus):
        if type(modulus) is not int or modulus <= 0:
            raise ValueError("a residue block requires a positive integer modulus")
        self.graph = graph
        self.divisor = graph.integer(modulus)

    def integer(self, value):
        return self.graph.integer(value)

    def define(self, script, args):
        if POLYNOMIAL_ARITIES.get(script) != len(args):
            raise ValueError("a residue block only supports polynomial arithmetic")
        return self.graph.define(script, args)

    def remainder(self, dividend, divisor, *, reuse=False):
        if divisor != self.divisor:
            raise ValueError("a residue block only supports its declared modulus")
        return dividend


def definition_steps(definitions):
    return [(node.script, node.args, (value,)) for value, node in definitions]


def emit_order(graph, ordered, returns, *, last_use, compact, trace=None):
    steps = definition_steps(ordered)
    stack = Layout(graph.inputs, use_counts(steps, returns), commutative=graph.commutative)
    # Graph emission retains its original definition stream. In particular,
    # formula traces include each defined slot before bytecode peepholes.
    return emit_layout(stack, steps, returns, last_use=last_use, compact=compact, trace=trace)


def emit_assertions(graph, checks, *, compact=False, reorder=False, optimize=False):
    """Consume required flags in source order.

    Reordering requires that each operation be total and observe only
    its explicit operands. Keep the shorter of the two schedules.
    Optimization compares numeric predicate fusion and grouped staging.
    """
    checks = set(checks)
    if checks.difference(graph.inputs, graph.definitions):
        raise ValueError("assertion refers to an undefined graph value")
    steps = [(VERIFY, (value,), ()) for value in graph.inputs if value in checks]
    for value, node in graph.live_definitions(checks):
        steps.append((node.script, node.args, (value,)))
        if value in checks:
            steps.append((VERIFY, (value,), ()))
    orders = [steps]
    if reorder:
        orders.append(list(assertion_dependencies(graph, checks)))
    scripts = []
    for order in orders:
        if compact and graph.packet_reads:
            order = stream_packet_reads(graph, order)
        scripts.append(emit_steps(graph.inputs, order, (), compact=compact, commutative=graph.commutative))
        if optimize:
            # Compare both staging strategies because saving bytes on an
            # individual operation can change later stack positions.
            scripts.extend(emit_steps(graph.inputs, order, (), compact=True,
                                      group_operands=grouped, trim_suffix=grouped, numeric_verify=True,
                                      commutative=graph.commutative)
                           for grouped in (False, True))
    return min(scripts, key=len)

def stream_packet_reads(graph, steps):
    uses = use_counts(steps)
    reads = {}
    for _, args, results in steps:
        read = graph.packet_reads.get(results[0]) if results else None
        if read is not None:
            packet, = args
            end, count, _ = reads.get(packet, (0, 0, None))
            if read.offset >= end:
                reads[packet] = (read.offset + read.width, count + 1, results[0])
    # The unread suffix replaces the original packet only when every live
    # use is a slice, and those slices consume disjoint ranges in order.
    tails = {packet: (packet, 0) for packet, (_, count, _) in reads.items()
             if count > 1 and uses[packet] == count}
    if not tails:
        return steps

    lowered = []
    next_slot = len(graph.inputs) + len(graph.definitions)
    for script, args, results in steps:
        read = graph.packet_reads.get(results[0]) if results else None
        if read is not None and args[0] in tails:
            packet, = args
            tail, position = tails[packet]
            args = (tail,)
            keep_tail = results[0] != reads[packet][2]
            script = read.emit(position, keep_tail=keep_tail)
            if keep_tail:
                remainder = Value(next_slot)
                next_slot += 1
                tails[packet] = (remainder, read.offset + read.width)
                results = (remainder, *results)
        lowered.append((script, args, results))
    return lowered

def assertion_dependencies(graph, checks):
    emitted = set(graph.inputs)
    for check in sorted(checks, key=lambda value: value.slot):
        pending = [(check, False)]
        while pending:
            value, ready = pending.pop()
            if value in emitted:
                continue
            node = graph.definitions[value]
            if ready:
                emitted.add(value)
                yield node.script, node.args, (value,)
            else:
                pending.append((value, True))
                pending.extend((operand, False) for operand in reversed(node.args) if operand not in emitted)
        yield VERIFY, (check,), ()


def search_order(graph, returns, *, width=96, trace=None):
    """Try alternative dependency orders for a bounded pure arithmetic graph."""
    definitions = graph.live_definitions(returns)
    if len(definitions) > 128:
        code = emit_order(graph, definitions, returns, last_use=True, compact=True, trace=trace)
        if trace is not None:
            trace["search"] = "graph_limit"
        return code
    source_order = emit_order(graph, definitions, returns, last_use=True, compact=True)
    masks = {value: 1 << index for index, (value, _) in enumerate(definitions)}
    operations = [(masks[value], sum(masks.get(arg, 0) for arg in set(node.args)), value, node)
                  for value, node in definitions]
    uses = use_counts(definition_steps(definitions), returns)
    beam = [(0, Layout(graph.inputs, uses, commutative=graph.commutative), ())]
    for _ in operations:
        candidates = {}
        for done, stack, path in beam:
            for flag, dependencies, value, node in operations:
                if done & flag or dependencies & ~done:
                    continue
                candidate = Layout(stack.slots, stack.uses.copy(), commutative=graph.commutative)
                candidate.execute(node.script, node.args, (value,), last_use=True, compact=True)
                candidate.code = stack.code + candidate.code
                state = done | flag, tuple(candidate.slots)
                previous = candidates.get(state)
                if previous is None or len(candidate.code) < len(previous[0].code):
                    candidates[state] = (candidate, (*path, value) if trace is not None else ())
        best = nsmallest(width, candidates.items(),
                         key=lambda entry: (len(entry[1][0].code), len(entry[1][0].slots)))
        beam = [(done, stack, path) for (done, _), (stack, path) in best]
    schedules = ((stack.finish(returns, last_use=True), path) for _, stack, path in beam)
    code, chosen = min(((source_order, None), *schedules), key=lambda entry: len(entry[0]))
    if trace is not None:
        # Trace only the selected order. Re-emit it with the same layout rules to
        # avoid storing stack snapshots for each losing beam candidate.
        ordered = definitions if chosen is None else [(value, graph.definitions[value]) for value in chosen]
        traced = emit_order(graph, ordered, returns, last_use=True, compact=True, trace=trace)
        if traced != code:
            raise AssertionError("traced stack order does not reproduce the selected Script")
        trace.update(order="source" if chosen is None else "beam", search="completed")
    return code
