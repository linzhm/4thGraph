"""A fixed Script decoder that leaves the original template and expanded bytes."""

from collections import defaultdict, deque
from dataclasses import dataclass
from heapq import heappop, heappush

from route_a_funding import _fragments, _matching_size
from shared.script import asm, push


START = asm("OP_DUP OP_3 OP_SPLIT OP_SWAP OP_BIN2NUM OP_SPLIT")
STEP = asm(
    "OP_3 OP_SPLIT OP_SWAP OP_BIN2NUM OP_SWAP OP_2 OP_SPLIT OP_SWAP OP_BIN2NUM "
    "OP_TOALTSTACK OP_SWAP OP_TOALTSTACK OP_OVER OP_FROMALTSTACK OP_SPLIT OP_NIP "
    "OP_FROMALTSTACK OP_SPLIT OP_DROP OP_ROT OP_SWAP OP_CAT OP_SWAP"
)
COMPACT_STEP = asm(
    "OP_5 OP_SPLIT OP_TOALTSTACK OP_3 OP_SPLIT OP_BIN2NUM OP_SWAP OP_BIN2NUM "
    "OP_2 OP_PICK OP_SWAP OP_SPLIT OP_NIP OP_SWAP OP_SPLIT OP_DROP OP_CAT OP_FROMALTSTACK"
)
END = asm("OP_0 OP_EQUALVERIFY OP_OVER OP_3 OP_SPLIT OP_DROP OP_BIN2NUM OP_SPLIT OP_NIP")
MAX_FRAGMENT_BYTES = 32767  # Positive two-byte ScriptNum.


def quote_repeated(fragment, count):
    """Leave the exact repeated bytes as data with logarithmic concatenations."""
    if count < 1:
        raise ValueError("empty decoder")
    script = push(fragment) + asm("OP_DUP")
    for digit in bin(count)[3:]:
        script += asm("OP_DUP OP_CAT")
        if digit == "1":
            script += asm("OP_OVER OP_CAT")
    return script + asm("OP_NIP")


@dataclass(frozen=True)
class Template:
    data: bytes
    steps: int
    step: bytes = STEP

    @property
    def program(self):
        return push(self.data) + START + self.step * self.steps + END

    @property
    def quote_decoder(self):
        return push(START) + quote_repeated(self.step, self.steps) + asm("OP_CAT") + push(END) + asm("OP_CAT")


def _legacy_fragments(raw):
    cursor = 0
    for data, code in _fragments(raw):
        source = None
        if code != push(data) + asm("OP_CAT"):
            source = raw.find(data, 0, cursor)
            if source < 0:
                raise ValueError("copy starts outside decoded prefix")
        for offset in range(0, len(data), MAX_FRAGMENT_BYTES):
            start = cursor + offset
            size = min(len(data) - offset, MAX_FRAGMENT_BYTES)
            yield start, start + size, None if source is None else source + offset
        cursor += len(data)


def prefix_matches(raw):
    """Find candidate copies that end inside the already reconstructed prefix."""
    seed_bytes = 16
    recent = defaultdict(lambda: deque(maxlen=64))
    for start in range(len(raw)):
        if start >= seed_bytes:
            recent[raw[start - seed_bytes:start]].append(start - seed_bytes)
        source, longest = 0, 0
        for previous in recent.get(raw[start:start + seed_bytes], ()):
            if start - previous > longest:
                size = _matching_size(raw, previous, start, seed_bytes)
                if size > longest:
                    source, longest = previous, size
        yield source, min(longest, MAX_FRAGMENT_BYTES)


def _compact_fragments(raw):
    """Choose literal and copy boundaries by serialized command and decoder cost."""
    command_bytes = 5 + len(COMPACT_STEP)
    # A literal fragment costs its length plus one command. A copy costs one
    # command at any end through the longest matching prefix substring.
    literals = deque([(0, 0)])
    copies = []
    parent = [(0, None)]
    cost = 0
    for start, (source, length) in enumerate(prefix_matches(raw)):
        end = start + 1
        if length > command_bytes:
            heappush(copies, (cost + command_bytes, -(start + length), start, source))
        while literals[0][1] < end - MAX_FRAGMENT_BYTES:
            literals.popleft()
        while copies and -copies[0][1] < end:
            heappop(copies)
        literal_cost, beginning = literals[0]
        cost = literal_cost + end + command_bytes
        previous = None
        if copies and copies[0][0] < cost:
            cost, _, beginning, previous = copies[0]
        parent.append((beginning, previous))
        while literals and literals[-1][0] >= cost - end:
            literals.pop()
        literals.append((cost - end, end))
    fragments = []
    end = len(raw)
    while end:
        beginning, source = parent[end]
        fragments.append((beginning, end, source))
        end = beginning
    return reversed(fragments)


def encode(raw, *, compact=False):
    if not raw or len(raw) >= 1 << 23:
        raise ValueError("unsupported template size")
    fragments = _compact_fragments(raw) if compact else _legacy_fragments(raw)
    literals = bytearray()
    commands = []
    cursor = 0
    for start, end, source in fragments:
        if start != cursor or (source is not None and source + end - start > start):
            raise ValueError("invalid template fragment")
        if source is None:
            offset = len(literals)
            literals.extend(raw[start:end])
        else:
            offset = source
        commands.append((source is None, offset, end - start))
        cursor = end
    if cursor != len(raw) or len(literals) + cursor >= 1 << 23:
        raise ValueError("unsupported template size")
    references = b"".join((start if literal else len(literals) + start).to_bytes(3, "little")
                          + count.to_bytes(2, "little") for literal, start, count in commands)
    return Template(len(literals).to_bytes(3, "little") + literals + references, len(commands),
                    COMPACT_STEP if compact else STEP)
