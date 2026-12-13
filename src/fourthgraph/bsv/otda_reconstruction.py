"""Reconstruct OTDA preimage bytes from Script constructors."""
from array import array
from dataclasses import dataclass
from zlib import crc32

from fourthgraph.bsv.script import asm, number, push


def _match_length(data, source, target, length):
    # Read only from the prefix that will already be on the stack. Grow the
    # probes from the known match so short matches have a small search cost.
    limit = min(target - source, len(data) - target)
    while length < limit:
        end = min(2 * length, limit)
        if not data.startswith(data[source + length:source + end], target + length):
            break
        length = end
    else:
        return length

    low, high = length, end - 1
    while low < high:
        middle = (low + high + 1) // 2
        if data.startswith(data[source + low:source + middle], target + low):
            low = middle
        else:
            high = middle - 1
    return low


def push_backreferenced_bytes(data):
    """Put exactly one byte string on the stack using functional unlocking."""
    marker_bytes = 12
    literal = push(data)
    if len(data) < 2 * marker_bytes:
        return literal

    # One early and one recent position per slot give a bounded search and
    # retain shared spans across outputs. Compare bytes after every hash hit.
    slots = min(1 << 18, 1 << (len(data) - 1).bit_length())
    first = array("q", [-1]) * slots
    recent = array("q", [-1]) * slots
    mask = slots - 1
    dup, cat = asm("OP_DUP"), asm("OP_CAT")
    drop_left, drop_right = asm("OP_SPLIT OP_NIP"), asm("OP_SPLIT OP_DROP")
    code = bytearray()
    position = literal_start = 0
    # Each reference copies the accumulated stack item. Bound that byte
    # traffic and emit any remaining suffix as a single literal push.
    copy_budget = 4_096 * len(data)
    while position + marker_bytes <= len(data) and position <= copy_budget:
        marker = data[position:position + marker_bytes]
        slot = crc32(marker) & mask
        source, width = -1, 0
        for candidate in (first[slot], recent[slot]):
            if candidate < 0 or candidate + marker_bytes > position or not data.startswith(marker, candidate):
                continue
            match = _match_length(data, candidate, position, marker_bytes)
            if match > width:
                source, width = candidate, match
        if width:
            if literal_start < position:
                code.extend(push(data[literal_start:position]))
                if literal_start:
                    code.extend(cat)
            code.extend(dup)
            if source:
                code.extend(number(source) + drop_left)
            if source + width < position:
                code.extend(number(width) + drop_right)
            code.extend(cat)
            copy_budget -= position
            literal_start = position + width

        end = max(position + 1, literal_start)
        for offset in range(position, end):
            slot = crc32(data[offset:offset + marker_bytes]) & mask
            if first[slot] < 0:
                first[slot] = offset
            recent[slot] = offset
        position = end

    if literal_start < len(data):
        code.extend(push(data[literal_start:]))
        if literal_start:
            code.extend(cat)
    return bytes(code) if len(code) < len(literal) else literal


def _repeated_run(data):
    """Find a run of at least eight identical blocks in a fixed byte string."""
    marker_width = 12
    previous = {}
    for second in range(len(data) - marker_width + 1):
        marker = data[second:second + marker_width]
        start = previous.get(marker)
        previous[marker] = second
        if start is None:
            continue
        width = second - start
        if width < marker_width or start + 8 * width > len(data):
            continue
        block = data[start:second]
        if not data.startswith(block * 7, second):
            continue
        end = start + 8 * width
        while data.startswith(block, end):
            end += width
        return start, block, end
    return None


def push_repeated_bytes(data):
    """Emit a Script that leaves exactly one fixed byte string on the stack."""
    parts = []
    while (run := _repeated_run(data)) is not None:
        start, block, end = run
        if start:
            parts.append(push(data[:start]))
        size = end - start
        copies = size // len(block)
        doublings = (copies - 1).bit_length()
        expanded = push(block) + asm("OP_DUP OP_CAT") * doublings
        if copies != 1 << doublings:
            expanded += number(size) + asm("OP_SPLIT OP_DROP")
        literal = push(data[start:end])
        parts.append(min(literal, expanded, key=len))
        data = data[end:]
    if not parts:
        return push(data)
    if data:
        parts.append(push(data))
    return parts[0] + b"".join(part + asm("OP_CAT") for part in parts[1:])


@dataclass(frozen=True)
class Reconstruction:
    program: bytes
    fixed_parts: tuple[bytes, ...]
    field_sizes: tuple[int, ...]

    def match(self, script):
        """Return the variable fields only when every fixed byte matches."""
        position = 0
        fields = []
        for fixed, width in zip(self.fixed_parts[:-1], self.field_sizes, strict=True):
            if not script.startswith(fixed, position):
                return None
            position += len(fixed)
            fields.append(script[position:position + width])
            position += width
        return tuple(fields) if script[position:] == self.fixed_parts[-1] and position <= len(script) else None

    def build(self, preimage, outputs, *, encode_prefix=push):
        """Replace a contiguous suffix of real outputs; preserve all preceding bytes."""
        slots = [(output, self.match(output.script), 0) for output in outputs]
        if not any(fields is not None for _, fields, _ in slots):
            return None
        return _build(preimage, slots, (self,), encode_prefix=encode_prefix)


def reconstruct_mixed(preimage, outputs, patterns, *, combine_programs=None):
    """Serialize outputs in signed order with the dictionaries actually used.

    A combined program must leave the same dictionary parts, in the same
    order, as running each selected constructor. Return None to use those
    constructors individually.
    """
    slots = []
    used = set()
    for output in outputs:
        for index, pattern in enumerate(patterns):
            fields = pattern.match(output.script)
            if fields is not None:
                used.add(index)
                slots.append((output, fields, index))
                break
        else:
            slots.append((output, None, None))
    if len(used) < 2:
        return None
    order = sorted(used)
    remap = {index: position for position, index in enumerate(order)}
    selected = tuple(patterns[index] for index in order)
    return _build(
        preimage,
        [(output, fields, remap.get(index)) for output, fields, index in slots],
        selected,
        constructor=combine_programs(selected) if combine_programs is not None else None,
    )


def shorter_reconstruction(preimage, outputs, patterns):
    """Select a fixed-output constructor only when it beats a literal push."""
    if not patterns:
        return None
    programs = [pattern.build(preimage, outputs) for pattern in patterns]
    if len(patterns) > 1:
        programs.append(reconstruct_mixed(preimage, outputs, patterns))
    literal_size = len(push(preimage))
    return min((code for code in programs if code is not None and len(code) < literal_size), key=len, default=None)


def _build(preimage, slots, patterns, *, constructor=None, encode_prefix=push):
    encoded = b"".join(output.serialize() for output, _, _ in slots)
    if not preimage.endswith(encoded, 0, len(preimage) - 8):
        raise ValueError("OTDA outputs differ from the signing preimage")

    cat = asm("OP_CAT")
    count = sum(len(pattern.fixed_parts) for pattern in patterns)
    base_depth = []
    next_depth = count
    for pattern in patterns:
        base_depth.append(next_depth)
        next_depth -= len(pattern.fixed_parts)

    program = bytearray(
        b"".join(pattern.program for pattern in patterns) if constructor is None else constructor
    )
    program.extend(encode_prefix(preimage[:-len(encoded) - 8]))
    for output, fields, index in slots:
        raw = output.serialize()
        if fields is None:
            program.extend(push(raw) + cat)
            continue
        program.extend(push(raw[:-len(output.script)]) + cat)
        depth = base_depth[index]
        for value in fields:
            program.extend(number(depth) + asm("OP_PICK OP_CAT") + push(value) + cat)
            depth -= 1
        program.extend(asm("OP_OVER OP_CAT") if depth == 1 else number(depth) + asm("OP_PICK OP_CAT"))
    program.extend(push(preimage[-8:]) + cat)
    if count == 2:
        # Keep the original R1 single-dictionary wire encoding.
        program.extend(asm("OP_ROT OP_DROP OP_SWAP OP_DROP"))
    else:
        program.extend(asm("OP_TOALTSTACK") + asm("OP_2DROP") * (count // 2)
                       + asm("OP_DROP") * (count % 2) + asm("OP_FROMALTSTACK"))
    return bytes(program)
