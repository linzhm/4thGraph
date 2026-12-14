"""Lower the Halo2 personalized BLAKE2b transcript using 64-bit Script words."""

from functools import reduce

from fourthgraph.bsv.script import encode_num
from fourthgraph.compiler.script.graph import Graph

IV = (
    0x6A09E667F3BCC908, 0xBB67AE8584CAA73B, 0x3C6EF372FE94F82B, 0xA54FF53A5F1D36F1,
    0x510E527FADE682D1, 0x9B05688C2B3E6C1F, 0x1F83D9ABFB41BD6B, 0x5BE0CD19137E2179,
)
SIGMA = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15),
    (14, 10, 4, 8, 9, 15, 13, 6, 1, 12, 0, 2, 11, 7, 5, 3),
    (11, 8, 12, 0, 5, 2, 15, 13, 10, 14, 3, 6, 7, 1, 9, 4),
    (7, 9, 3, 1, 13, 12, 11, 14, 2, 6, 5, 10, 4, 0, 15, 8),
    (9, 0, 5, 7, 2, 4, 10, 15, 14, 1, 11, 12, 6, 8, 3, 13),
    (2, 12, 6, 10, 0, 11, 8, 3, 4, 13, 7, 5, 15, 14, 1, 9),
    (12, 5, 1, 15, 14, 13, 4, 10, 0, 7, 6, 3, 9, 2, 8, 11),
    (13, 11, 7, 14, 12, 1, 3, 9, 5, 0, 15, 4, 8, 6, 2, 10),
    (6, 15, 14, 9, 11, 3, 0, 8, 12, 2, 13, 7, 1, 4, 10, 5),
    (10, 2, 8, 4, 7, 6, 1, 5, 15, 11, 9, 14, 3, 12, 13, 0),
)
LANES = (
    (0, 4, 8, 12), (1, 5, 9, 13), (2, 6, 10, 14), (3, 7, 11, 15),
    (0, 5, 10, 15), (1, 6, 11, 12), (2, 7, 8, 13), (3, 4, 9, 14),
)
BLOCK = 128
MASK = (1 << 64) - 1


def initial_state():
    parameter_block = bytearray(64)
    parameter_block[:4] = bytes((64, 0, 1, 1))
    parameter_block[48:64] = b"Halo2-Transcript"
    return bytes(a ^ b for a, b in zip(b"".join(v.to_bytes(8, "little") for v in IV), parameter_block, strict=True))


def compress(ops, state, block, counter, final, *, compact=False):
    h = [ops.unsigned(ops.cut(state, i, 8)) for i in range(0, 64, 8)]
    m = [ops.unsigned(ops.cut(block, i, 8)) for i in range(0, BLOCK, 8)]
    v = h + list(IV)
    v[12] ^= counter
    if final:
        v[14] ^= MASK

    def add64(*words):
        return ops.op("OP_MOD", reduce(lambda a, b: ops.op("OP_ADD", a, b), words), MASK + 1)

    def rotate_xor(a, b, count):
        if compact:
            if count == 63:
                return ops.fragment("halo2-rol64-one", ops.fragment("halo2-xor64", a, b))
            return ops.fragment("halo2-xor-ror64-reuse-sign", a, b, parameters=(count // 8,))
        if count % 8 == 0:
            return ops.fragment("halo2-xor-ror64-bytes", a, b, parameters=(count // 8,))
        powers = (encode_num(1 << count), encode_num(1 << (64 - count)))
        return ops.fragment("halo2-ror64", ops.fragment("halo2-xor64", a, b), parameters=powers)

    for order in (*SIGMA, *SIGMA[:2]):
        for i, (a, b, c, d) in enumerate(LANES):
            v[a] = add64(v[a], v[b], m[order[2*i]])
            v[d] = rotate_xor(v[d], v[a], 32)
            v[c] = add64(v[c], v[d])
            v[b] = rotate_xor(v[b], v[c], 24)
            v[a] = add64(v[a], v[b], m[order[2*i + 1]])
            v[d] = rotate_xor(v[d], v[a], 16)
            v[c] = add64(v[c], v[d])
            v[b] = rotate_xor(v[b], v[c], 63)
    if compact:
        output = [ops.fragment("halo2-xor-three-le64", h[i], v[i], v[i + 8]) for i in range(8)]
    else:
        output = [ops.le(ops.fragment("halo2-xor64", ops.fragment("halo2-xor64", h[i], v[i]), v[i + 8]), 8)
                  for i in range(8)]
    return ops.concat(*output)


class Blake2b:
    def __init__(self, ops, *, compact=False):
        self.ops = ops
        self.compact = compact
        self.state = ops.value(initial_state())
        self.offset = 0
        self.pending = None
        self.size = 0

    def fragment(self, counter, final):
        # Schedule each compression separately to bound live stack depth across squeezes.
        graph = Graph(2)
        ops = type(self.ops)(graph, self.ops.forth)
        digest = compress(ops, *graph.inputs, counter, final, compact=self.compact)
        return graph.emit((digest,), compact=True)

    def absorb(self, data, size):
        self.pending = data if self.size == 0 else self.ops.concat(self.pending, data)
        self.size += size
        while self.size > BLOCK:
            block = self.ops.cut(self.pending, 0, BLOCK)
            self.offset += BLOCK
            self.state = self.ops.graph.define(self.fragment(self.offset, False), (self.state, block))
            self.size -= BLOCK
            self.pending = self.ops.cut(self.pending, BLOCK, self.size)

    def digest(self):
        padding = bytes(BLOCK - self.size)
        block = self.ops.concat(self.pending, padding) if padding else self.pending
        return self.ops.graph.define(self.fragment(self.offset + self.size, True), (self.state, block))
