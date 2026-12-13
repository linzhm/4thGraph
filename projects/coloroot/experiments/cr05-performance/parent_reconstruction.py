"""Compile a lossless opening of a verifier parent as an unlocking Script."""

from collections import defaultdict, deque

from fourthgraph.bsv.script import asm, number, push, tile_top


MIN_MATCH = 10
CANDIDATES = 16
BLOCK_BYTES = 32_768
CAT = asm("OP_CAT")
DUP = asm("OP_DUP")
DROP_LEFT = asm("OP_SPLIT OP_NIP")
DROP_RIGHT = asm("OP_SPLIT OP_DROP")


def _match_length(block, start, offset):
    """Find the common prefix, including a repeating match if the ranges overlap."""
    low = MIN_MATCH
    high = len(block) - start
    while low < high:
        middle = (low + high + 1) // 2
        if block[start:start + middle] == block[offset:offset + middle]:
            low = middle
        else:
            high = middle - 1
    return low


def _copy_from_prefix(start, offset, size):
    """Append bytes from an already reconstructed block and keep the full prefix."""
    suffix_size = start - offset
    program = DUP
    if offset:
        program += number(offset) + DROP_LEFT
    available = suffix_size
    if size > suffix_size:
        copies = (size + suffix_size - 1) // suffix_size
        program += tile_top(copies)
        available *= copies
    if size < available:
        program += number(size) + DROP_RIGHT
    return program + CAT


def _encode_block(block):
    offsets = defaultdict(lambda: deque(maxlen=CANDIDATES))
    literal_start = position = 0
    program = bytearray()

    def literal(start, stop):
        if start < stop:
            program.extend(push(block[start:stop]))
            if start:
                program.extend(CAT)

    while position + MIN_MATCH <= len(block):
        key = block[position:position + MIN_MATCH]
        best_length = best_savings = 0
        best = b""
        for offset in reversed(offsets.get(key, ())):
            length = _match_length(block, position, offset)
            candidate = _copy_from_prefix(position, offset, length)
            savings = length - len(candidate)
            if savings > best_savings:
                best_length, best_savings, best = length, savings, candidate
            if length == len(block) - position:
                break
        next_position = position + 1
        if best_savings > 3:  # Account for splitting an adjacent literal push.
            literal(literal_start, position)
            program.extend(best)
            literal_start = next_position = position + best_length
        for offset in range(position, min(next_position, len(block) - MIN_MATCH + 1)):
            offsets[block[offset:offset + MIN_MATCH]].append(offset)
        position = next_position
    literal(literal_start, len(block))
    return min((push(block), bytes(program)), key=len)


def encode_opening(raw: bytes, *, block_bytes: int = BLOCK_BYTES) -> bytes:
    """Emit Script leaving one exact byte string without consuming prior stack data."""
    if not isinstance(raw, bytes) or type(block_bytes) is not int or block_bytes <= 0:
        raise ValueError("expected raw parent bytes and a positive block size")
    if not raw:
        return push(raw)
    program = bytearray()
    for offset in range(0, len(raw), block_bytes):
        program.extend(_encode_block(raw[offset:offset + block_bytes]))
        if offset:
            program.extend(CAT)
    return min((push(raw), bytes(program)), key=len)
