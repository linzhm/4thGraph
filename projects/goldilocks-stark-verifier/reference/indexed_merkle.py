"""Experimental direct Merkle sibling lookup using the existing assertion graph."""

from fourthgraph.bsv.script import asm, number, push
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.verification.stark.proof import DIGEST, Packet
from fourthgraph.verification.stark.script import Script

from measure_merkle_sharing import PROFILE, segments


class IndexedMerkle(Script):
    def __init__(self, source):
        super().__init__(PROFILE, source)
        packet, = self.graph.inputs
        layout = tuple(segments())
        body_size = sum(width + 2 * nodes for width, nodes in layout)
        max_nodes = sum(nodes for _, nodes in layout)
        count = self.unsigned(self.slice(packet, 0, 2))
        dictionary_size = self.op("OP_MUL", count, DIGEST)
        self.checks.extend((
            self.op("OP_LESSTHAN", 0, count),
            self.op("OP_LESSTHAN", count, max_nodes + 1),
            self.op("OP_NUMEQUAL", self.graph.define(asm("OP_SIZE OP_NIP"), (packet,)),
                    self.op("OP_ADD", dictionary_size, 2 + body_size)),
        ))
        tail = self.graph.define(number(2) + asm("OP_SPLIT OP_NIP"), (packet,))
        dictionary = self.graph.define(asm("OP_SPLIT OP_DROP"), (tail, dictionary_size))
        body = self.graph.define(asm("OP_SPLIT OP_NIP"), (tail, dictionary_size))
        lookup = (push(b"\x00") + asm("OP_CAT OP_BIN2NUM") + number(DIGEST)
                  + asm("OP_MUL OP_SPLIT OP_NIP") + number(DIGEST) + asm("OP_SPLIT OP_DROP"))
        sibling_offsets = {}
        regions = []
        original = compact = 0
        for width, nodes in layout:
            regions.append((original, original + width, compact - original))
            original += width
            compact += width
            for _ in range(nodes):
                sibling_offsets[original] = compact
                original += DIGEST
                compact += 2

        def read(offset, width):
            if offset in sibling_offsets:
                if width != DIGEST:
                    raise ValueError("invalid Merkle sibling read")
                index = self.slice(body, sibling_offsets[offset], 2)
                return self.graph.define(lookup, (dictionary, index))
            for start, end, delta in regions:
                if start <= offset and offset + width <= end:
                    return self.slice(body, offset + delta, width)
            raise ValueError("read crosses an indexed packet boundary")

        self.packet = Packet(read)


    def entry_forth(self):
        return "bsv-empty op-depth op-1 op-numequalverify stark-assertions op-1"


def indexed_lock(public, source):
    forth = IndexedMerkle(source).generate(public)
    return ScriptBuilder(forth, source_path=source).emit("stark-lock")
