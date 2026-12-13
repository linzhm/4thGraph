"""Measure a reversible sibling dictionary for existing running-sum packets."""

import argparse
import json
from pathlib import Path

from fourthgraph.bsv.artifacts import script_listing
from fourthgraph.bsv.script import push
from fourthgraph.verification.stark.proof import DIGEST, GOLDILOCKS_RUNNING_SUM as PROFILE, LOG_LDE, LOG_TRACE, QUERIES


def segments():
    """Yield the number of non-path bytes and siblings in each original segment."""
    yield PROFILE.header_size, 0
    for _ in range(QUERIES):
        yield PROFILE.extension_width + 2 * PROFILE.width, LOG_LDE
        yield PROFILE.extension_width, LOG_LDE
        for depth in range(LOG_LDE - 1, LOG_LDE - LOG_TRACE - 1, -1):
            yield PROFILE.extension_width, depth


def encode(packet):
    if len(packet) != PROFILE.witness_size:
        raise ValueError("unexpected running-sum packet size")
    dictionary = {}
    body = bytearray()
    offset = 0
    for width, count in segments():
        body.extend(packet[offset:offset + width])
        offset += width
        for _ in range(count):
            digest = packet[offset:offset + DIGEST]
            index = dictionary.setdefault(digest, len(dictionary))
            body.extend(index.to_bytes(2, "little"))
            offset += DIGEST
    return len(dictionary).to_bytes(2, "little") + b"".join(dictionary) + body


def decode(encoded):
    count = int.from_bytes(encoded[:2], "little")
    start = 2 + count * DIGEST
    body_size = sum(width + 2 * nodes for width, nodes in segments())
    if not 0 < count <= QUERIES * (2 * LOG_LDE + sum(range(LOG_LDE - LOG_TRACE, LOG_LDE))) or len(encoded) != start + body_size:
        raise ValueError("invalid dictionary size or packet framing")
    dictionary = [encoded[i:i + DIGEST] for i in range(2, start, DIGEST)]
    packet = bytearray()
    for width, nodes in segments():
        packet.extend(encoded[start:start + width])
        start += width
        for _ in range(nodes):
            index = int.from_bytes(encoded[start:start + 2], "little")
            if index >= count:
                raise ValueError("dictionary index out of range")
            packet.extend(dictionary[index])
            start += 2
    if encode(bytes(packet)) != encoded:
        raise ValueError("noncanonical dictionary")
    return bytes(packet)


def measure(unlock):
    op, = script_listing(unlock)
    packet = bytes.fromhex(op["data_hex"]) if op["op"] == "PUSH" else b""
    if push(packet) != unlock:
        raise ValueError("expected one canonical packet push")
    encoded = encode(packet)
    if decode(encoded) != packet:
        raise ValueError("dictionary round-trip changed the packet")
    total = sum(nodes for _, nodes in segments())
    unique = int.from_bytes(encoded[:2], "little")
    return {"path_nodes": total, "unique_digests": unique, "repeated_digests": total - unique,
            "original_unlock_bytes": len(unlock), "dictionary_unlock_bytes": len(push(encoded)),
            "saved_unlock_bytes": len(unlock) - len(push(encoded))}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path)
    args = parser.parse_args()
    print(json.dumps({case: measure((args.fixtures / case / "unlock.bin").read_bytes())
                      for case in ("ordinary", "wrap")}, indent=2))
