"""Lower explicitly compacted, build-time byte constants to Script."""

import re

from fourthgraph.bsv.script import asm, number, push, script_operations, tile_top


MAX_COMPACT_BYTES = 4096
_CAT = asm("OP_CAT")
_ZERO_RUN = re.compile(rb"\x00+")


def _zero_fill(width):
    return number(0) + number(width) + asm("OP_NUM2BIN")


def _encoding_cost(code):
    return len(code), sum(1 for _ in script_operations(code))


def compact_push(data):
    """Append one exact byte item using the smallest supported encoding."""
    literal = push(data)
    width = len(data)
    if not 3 <= width <= MAX_COMPACT_BYTES:
        return literal

    body = data.strip(b"\x00")
    if not body:
        return _zero_fill(width)

    candidates = [literal]
    # The first nonzero rotation matching data gives its shortest whole period.
    period = (data + data).find(data, 1)
    copies = width // period
    for periods in range(1, copies):
        if copies % periods == 0:
            # A longer seed can use fewer concatenations than the shortest seed.
            candidates.append(push(data[:period * periods]) + tile_top(copies // periods))

    start = data.find(body)
    end = start + len(body)
    if start:
        candidates.append(_zero_fill(start) + push(data[start:]) + _CAT)
    if end < width:
        candidates.append(push(data[:end]) + _zero_fill(width - end) + _CAT)
    if start and end < width:
        candidates.append(_zero_fill(start) + push(body) + _CAT + _zero_fill(width - end) + _CAT)

    run = max(_ZERO_RUN.finditer(body), key=lambda match: match.end() - match.start(), default=None)
    if run is not None:
        first, last = start + run.start(), start + run.end()
        candidates.append(push(data[:first]) + _zero_fill(last - first) + _CAT + push(data[last:]) + _CAT)

    return min(candidates, key=_encoding_cost)
