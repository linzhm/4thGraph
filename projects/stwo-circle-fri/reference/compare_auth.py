"""Compare two native Stwo FRI paths with one shared-parent Script path."""

import argparse
from hashlib import blake2s, sha256
import json
from pathlib import Path

from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, validate_spend
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.compiler.script.graph import Graph
from fourthgraph.compiler.script.source import render_assertion_graph

PROJECT = Path(__file__).resolve().parents[1]
FORTH = PROJECT / "blake2s_words.fth"
HASH_BYTES = 32
LEAF_BYTES = 16
M31 = (1 << 31) - 1
ENTRY = "stwo-auth-pair-lock"


def le(value):
    return value.to_bytes(4, "little")


# RFC 7693 BLAKE2s IV and message permutations. Each leaf and branch fits in a
# single final block, with its unpadded byte length as the counter.
IV = (0x6A09E667, 0xBB67AE85, 0x3C6EF372, 0xA54FF53A,
      0x510E527F, 0x9B05688C, 0x1F83D9AB, 0x5BE0CD19)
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
MIX_GROUPS = ((0, 4, 8, 12), (1, 5, 9, 13), (2, 6, 10, 14), (3, 7, 11, 15),
              (0, 5, 10, 15), (1, 6, 11, 12), (2, 7, 8, 13), (3, 4, 9, 14))


class AuthCompiler:
    def __init__(self, *, fused_additions=False, truncate_additions=False, window_rotations=False):
        self.source = FORTH.read_text(encoding="utf-8")
        self.window_rotations = window_rotations
        self.fused_additions = fused_additions
        self.truncate_additions = truncate_additions
        suffix = "-low32" if truncate_additions else ""
        self.add_word_fragment = "stwo-add-word" + suffix
        self.add_three_words_fragment = "stwo-add-three-words" + suffix
        self.builder = ScriptBuilder(self.source, source_path=FORTH)
        self.graph = Graph(1)
        self.packet, = self.graph.inputs
        self.checks = []
        self.fragments = {}

    def value(self, value):
        if isinstance(value, bytes):
            return self.graph.define(push(value))
        return self.graph.integer(value) if type(value) is int else value

    def op(self, name, *args):
        return self.graph.define(asm(name), tuple(map(self.value, args)))

    def fragment(self, name, *args):
        code = self.builder.emit(name, b"")
        self.fragments[code] = name
        return self.graph.define(code, tuple(map(self.value, args)))

    def concat(self, parts):
        first, *rest = parts
        for part in rest:
            first = self.op("OP_CAT", first, part)
        return first

    def word_add(self, left, right):
        if right == bytes(4):
            return left
        return self.fragment(self.add_word_fragment, left, right)

    def hash_mix(self, state, indices, x, y):
        a, b, c, d = (state[index] for index in indices)
        for message, r1, r2 in ((x, 16, 12), (y, 8, 7)):
            if self.fused_additions and message != bytes(4):
                a = self.fragment(self.add_three_words_fragment, a, b, message)
            else:
                a = self.word_add(self.word_add(a, b), message)
            d = self.fragment(f"stwo-ror-{r1}", self.op("OP_XOR", d, a))
            c = self.word_add(c, d)
            rotation = f"stwo-ror-{r2}" + ("-window" if self.window_rotations else "")
            b = self.fragment(rotation, self.op("OP_XOR", b, c))
        for index, value in zip(indices, (a, b, c, d), strict=True):
            state[index] = value

    def blake2s(self, data, size):
        words = [self.graph.packet_slice(data, offset, 4) for offset in range(0, size, 4)]
        words.extend([bytes(4)] * (16 - len(words)))
        initial = (IV[0] ^ 0x01010020, *IV[1:])
        state = list(initial + IV)
        state[12] ^= size
        state[14] ^= 0xFFFFFFFF
        state = list(map(le, state))
        for permutation in SIGMA:
            for index, group in enumerate(MIX_GROUPS):
                x, y = (words[j] for j in permutation[2 * index:2 * index + 2])
                self.hash_mix(state, group, x, y)
        return self.concat(self.op("OP_XOR", le(iv), self.op("OP_XOR", a, b))
                           for iv, a, b in zip(initial, state[:8], state[8:], strict=True))

    def parent(self, left, right):
        return self.blake2s(self.concat((left, right)), 2 * HASH_BYTES)

    def ascend(self, value, position, siblings):
        for sibling in siblings:
            value = (self.parent(sibling, value) if position & 1 else
                     self.parent(value, sibling))
            position >>= 1
        return value

    def build(self, root, position, depth, shared):
        left = self.graph.packet_slice(self.packet, 0, LEAF_BYTES)
        right = self.graph.packet_slice(self.packet, LEAF_BYTES, LEAF_BYTES)
        for data in (left, right):
            for i in range(0, LEAF_BYTES, 4):
                raw = self.graph.packet_slice(data, i, 4)
                num = self.fragment("stark-le-unsigned", raw)
                self.checks.append(self.op("OP_LESSTHAN", num, M31))
        left_hash = self.blake2s(left, LEAF_BYTES)
        right_hash = self.blake2s(right, LEAF_BYTES)

        def upper_path(start):
            return [self.graph.packet_slice(self.packet, start + HASH_BYTES * i, HASH_BYTES)
                    for i in range(depth - 1)]

        offset = 2 * LEAF_BYTES
        first = upper_path(offset)
        packet_bytes = offset + (depth - 1) * HASH_BYTES
        if shared:
            common = self.parent(left_hash, right_hash)
            self.checks.append(self.op("OP_EQUAL", self.ascend(common, position >> 1, first), root))
        else:
            second = upper_path(packet_bytes)
            packet_bytes += (depth - 1) * HASH_BYTES
            for value, index, path in ((left_hash, position, [right_hash, *first]),
                                       (right_hash, position + 1, [left_hash, *second])):
                self.checks.append(self.op("OP_EQUAL", self.ascend(value, index, path), root))
        body = render_assertion_graph(self.graph, self.checks, "stwo-auth-check",
                                      schedule="ordered", input_names=("packet",), fragments=self.fragments)
        entry = (f"\n: {ENTRY} ( -- script )\n"
                 f"    bsv-empty {packet_bytes} stark-packet-entry stwo-auth-check op-1\n;\n")
        source = self.source + body + entry
        return ScriptBuilder(source, source_path=FORTH).emit(ENTRY)


def packet_for(pair, shared):
    leaves = b"".join(le(limb) for row in pair["leaves"] for limb in row)
    upper = bytes.fromhex("".join(pair["upper_siblings"]))
    return leaves + (upper if shared else upper * 2)


def verify_native_path(pair):
    value = blake2s(b"".join(blake2s(b"".join(map(le, row))).digest()
                            for row in pair["leaves"])).digest()
    index = pair["left_position"] >> 1
    for sibling in map(bytes.fromhex, pair["upper_siblings"]):
        value = blake2s(sibling + value if index & 1 else value + sibling).digest()
        index >>= 1
    if value.hex() != pair["root"]:
        raise ValueError("opening does not match its native first-layer commitment")


def replay(lock, packet):
    peak = [0, 0, 0]

    def record(main, alt):
        observed = (len(main), len(alt), sum(map(len, main)) + sum(map(len, alt)))
        for i, value in enumerate(observed):
            peak[i] = max(peak[i], value)

    try:
        stack, alt = evaluate(push(packet) + lock, observe_stack=record)
    except ScriptError:
        return False, peak
    return stack == [b"\x01"] and not alt, peak


def engine_check(lock, packet, other):
    parent = Transaction((Input(bytes(32), 0),), (Output(10_000, lock),))
    candidate = Transaction((Input(parent.txid_wire(), 0),), (Output(9_000, asm("OP_1")),))
    report = {}
    for name, activation in (("genesis", 200), ("chronicle", 120)):
        request = {
            "schema": REQUEST_SCHEMA,
            "parents": [parent.serialize().hex()],
            "utxo_heights": [120],
            "spend_height": 121,
            "activation_height": activation,
        }
        receipts = [validate_spend({**request, "transaction_hex": candidate.with_script(
                    0, push(data)).serialize().hex()}) for data in (packet, other)]
        if [receipt["status"] for receipt in receipts] != ["accepted", "rejected"]:
            raise ValueError(f"unexpected Chain-gang verdicts at {name}")
        report[name] = {
            "engine": receipts[0]["engine"], "scope": receipts[0]["scope"],
            "matched": "accept", "other_commitment": "reject",
        }
    return report


def compare(native, *, chain_gang=False):
    if len(native["cases"]) != 2:
        raise ValueError("need the two fixed native proofs")
    depth = native["query_log_size"]
    pairs = [case["first_layer_pair"] for case in native["cases"]]
    for pair in pairs:
        verify_native_path(pair)
        position = pair["left_position"]
        if not 0 <= position < 1 << depth or position & 1:
            raise ValueError("left position must identify an even leaf in the committed tree")
        if len(pair["upper_siblings"]) != depth - 1:
            raise ValueError("path height differs from the native committed domain")
    rows = []
    for index, pair in enumerate(pairs):
        row = {"root": pair["root"], "left_position": pair["left_position"]}
        for name, shared in (("independent", False), ("shared_parent", True)):
            packet = packet_for(pair, shared)
            lock = AuthCompiler().build(bytes.fromhex(pair["root"]), pair["left_position"], depth, shared)
            accepted, (main, alt, payload) = replay(lock, packet)
            other = packet_for(pairs[1 - index], shared)
            swapped, _ = replay(lock, other)
            if not accepted or swapped:
                raise ValueError(f"unexpected {name} Script verdicts")
            row[name] = {
                "lock_bytes": len(lock), "unlock_bytes": len(push(packet)),
                "lock_sha256": sha256(lock).hexdigest(),
                "peak_main_items": main, "peak_alt_items": alt, "peak_stack_payload_bytes": payload,
                "matched": "accept", "other_commitment": "reject",
            }
            if chain_gang:
                row[name]["chain_gang"] = engine_check(lock, packet, other)
        if row["shared_parent"]["lock_bytes"] >= row["independent"]["lock_bytes"]:
            raise ValueError("shared path did not reduce lock size")
        rows.append(row)
    return {"scope": "fixed first-layer sibling pair only; no FRI fold or full Script verifier", "cases": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native_report", type=Path)
    parser.add_argument("--chain-gang", action="store_true",
                        help="also validate complete synthetic spends through the pinned binding")
    args = parser.parse_args()
    print(json.dumps(compare(json.loads(args.native_report.read_text()), chain_gang=args.chain_gang),
                     indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
