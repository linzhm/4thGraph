"""Offline lossless transport experiment for the fixed Namespace credit proof.

No new Script format. Always pass the expanded proof to the ordinary verifier.
"""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from fourthgraph.verification.stark.proof import (
    DIGEST, LOG_LDE, LOG_TRACE, QUERIES, Packet, Transcript, read_header, witness_packet,
)
from verify_stark_transfer import FIELD, PUBLIC, prove


def layout(data):
    if len(data) < FIELD.header_size:
        raise ValueError("truncated header")
    packet = Packet(lambda i, n: data[i:i+n])
    transcript = Transcript(FIELD, PUBLIC, read_header(FIELD, packet))
    indices = [transcript.query_index() for _ in range(QUERIES)]
    # Key = (tree, level, position). Level -1 means a row or FRI sibling value.
    keys = []
    for index in indices:
        for tree in range(2 + LOG_TRACE):
            shift = max(0, tree - 1)
            row = index if tree < 2 else (index >> (shift - 1)) ^ 1
            keys.append((tree, -1, row))
            for level in range(LOG_LDE - shift):
                keys.append((tree, level, (index >> (level + shift)) ^ 1))
    return indices, keys


def width(key):
    return FIELD.extension_width if key[1] == -1 else DIGEST


def plan(keys):
    # Only derive a hash when both children are available. FRI sibling
    # values alone do not supply a complete ordered FRI leaf.
    required = set(keys)
    leaves = [(t, 0, i) for t, level, i in required if level == -1 and t < 2]
    derived = set(leaves)
    parents = []
    levels = [set() for _ in range(LOG_LDE + 1)]
    for tree, level, index in required | derived:
        if level >= 0:
            levels[level].add((tree, index))
    for level in range(LOG_LDE):
        nodes = levels[level]
        for tree, index in nodes:
            if index % 2 == 0 and (tree, index+1) in nodes:
                parent = (tree, level+1, index//2)
                parents.append(parent)
                derived.add(parent)
                levels[level+1].add((tree, index//2))
    return sorted(required - derived), leaves, parents


def pack(proof):
    if len(proof) != FIELD.proof_size:
        raise ValueError("unexpected native length")
    _, keys = layout(proof)
    values = {}
    pos = FIELD.header_size
    for key in keys:
        end = pos + width(key)
        value = proof[pos:end]
        if values.setdefault(key, value) != value:
            raise ValueError("inconsistent repeated opening")
        pos = end
    needed, _, _ = plan(keys)
    packed = proof[:FIELD.header_size] + b''.join(values[k] for k in needed)
    if unpack(packed) != proof:
        raise ValueError("reconstructed path differs")
    return packed


def unpack(data):
    _, keys = layout(data)
    needed, leaves, parents = plan(keys)
    if len(data) != FIELD.header_size + sum(map(width, needed)):
        raise ValueError("unexpected packed length")
    values = {}
    pos = FIELD.header_size
    for key in needed:
        values[key] = data[pos:pos+width(key)]
        pos += width(key)
    for t, h, i in leaves:
        values[t, h, i] = sha256(b'\x00' + values[t, -1, i]).digest()
    for t, h, i in parents:
        values[t, h, i] = sha256(b'\x01' + values[t, h-1, i*2] + values[t, h-1, i*2+1]).digest()
    return data[:FIELD.header_size] + b''.join(values[k] for k in keys)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--proof', type=Path, help='reuse a local credits.proof for sizing only')
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        proof = args.proof.read_bytes() if args.proof else prove(Path(tmp))
    indices, keys = layout(proof)
    compact = pack(proof)
    restored = unpack(compact)
    packet = witness_packet(FIELD, PUBLIC, restored)
    if packet != witness_packet(FIELD, PUBLIC, proof):
        raise ValueError("witness differs")
    print("native_sha256", sha256(proof).hexdigest())
    print("queries", len(indices), "distinct", len(set(indices)))
    print("native", len(proof), "coordinate_only", FIELD.header_size + sum(map(width, set(keys))),
          "compact", len(compact), "unchanged_script_packet", len(packet))
