"""Generate and replay the fixed Stwo Circle FRI Script verifier."""

import argparse
from hashlib import sha256
from itertools import chain
import json
from pathlib import Path

from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, validate_spend
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.compiler.script.graph import Graph
from fourthgraph.compiler.script.source import render_assertion_graph

from circle_profile import (CIRCLE_LOG, HASH_BYTES, LINE_LOG, P, PACKET_BYTES, PROFILE,
                     QM_BYTES, Statement, half_odds_point, le, witness_packet)

PROJECT = Path(__file__).resolve().parents[1]
FIXTURE = PROJECT / "versions/v0.1.0/fixture.json"
FORTH = PROJECT / "verifier.fth"
ENTRY = "stwo-fri-lock"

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


class Script:
    def __init__(self):
        self.source = FORTH.read_text(encoding="utf-8")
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
        return self.fragment("stwo-add-word", left, right)

    def hash_mix(self, state, indices, x, y):
        a, b, c, d = (state[index] for index in indices)
        for message, r1, r2 in ((x, 16, 12), (y, 8, 7)):
            a = self.word_add(self.word_add(a, b), message)
            d = self.fragment(f"stwo-ror-{r1}", self.op("OP_XOR", d, a))
            c = self.word_add(c, d)
            b = self.fragment(f"stwo-ror-{r2}", self.op("OP_XOR", b, c))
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

    def decode(self, data, count=QM_BYTES // 4):
        limbs = tuple(self.fragment("stark-le-unsigned", self.graph.packet_slice(data, i, 4))
                      for i in range(0, 4 * count, 4))
        self.checks.extend(self.op("OP_LESSTHAN", limb, P) for limb in limbs)
        return limbs

    def encode(self, limbs):
        return self.concat(self.fragment("stwo-encode-m31", limb) for limb in limbs)

    def add(self, a, b):
        return self.op("OP_MOD", self.op("OP_ADD", a, b), P)

    def sub(self, a, b):
        # Canonical inputs make this difference nonnegative before OP_MOD.
        return self.op("OP_MOD", self.op("OP_SUB", self.op("OP_ADD", a, P), b), P)

    def mul(self, a, b):
        return self.op("OP_MOD", self.op("OP_MUL", a, b), P)

    def cm_mul(self, left, right):
        a, b = left
        c, d = right
        return self.sub(self.mul(a, c), self.mul(b, d)), self.add(self.mul(a, d), self.mul(b, c))

    def qm_mul(self, left, right):
        # QM31 = CM31[u]/(u^2 - (2+i)), where i^2 = -1.
        a, b = left[:2], left[2:]
        c, d = right[:2], right[2:]
        ac = self.cm_mul(a, c)
        rbd = self.cm_mul((2, 1), self.cm_mul(b, d))
        ad = self.cm_mul(a, d)
        bc = self.cm_mul(b, c)
        return tuple(self.add(x, y) for x, y in zip(chain(ac, ad), chain(rbd, bc), strict=True))

    def fold(self, left_bytes, right_bytes, alpha, twiddle):
        left, right = self.decode(left_bytes), self.decode(right_bytes)
        even = tuple(self.add(x, y) for x, y in zip(left, right, strict=True))
        inverse = pow(twiddle, -1, P)
        odd = tuple(self.mul(self.sub(x, y), inverse) for x, y in zip(left, right, strict=True))
        mixed = self.qm_mul(alpha, odd)
        return self.encode(self.add(x, y) for x, y in zip(even, mixed, strict=True))

    def parent_hash(self, left, right):
        return self.blake2s(self.concat((left, right)), 2 * HASH_BYTES)

    def authenticate_path(self, current, siblings, position, root):
        for sibling in siblings:
            pair = (sibling, current) if position & 1 else (current, sibling)
            current = self.parent_hash(*pair)
            position >>= 1
        self.checks.append(self.op("OP_EQUAL", current, root))

    def stage(self, value, alpha, twiddle, position, root, offset, log_size):
        sibling = self.graph.packet_slice(self.packet, offset, QM_BYTES)
        path_start = offset + QM_BYTES
        siblings = [self.graph.packet_slice(self.packet, path_start + i * HASH_BYTES, HASH_BYTES)
                    for i in range(log_size - 1)]
        left, right = (sibling, value) if position & 1 else (value, sibling)
        pair = self.parent_hash(self.blake2s(left, QM_BYTES), self.blake2s(right, QM_BYTES))
        self.authenticate_path(pair, siblings, position >> 1, root)
        return self.fold(left, right, alpha, twiddle)

    def verify_fri(self, statement, query_value, circle_alpha, line_alpha, position):
        _, circle_y = half_odds_point(position & ~1, CIRCLE_LOG)
        line_position = position >> 1
        line_x, _ = half_odds_point(line_position & ~1, LINE_LOG)
        line_value = self.stage(query_value, circle_alpha, circle_y,
                                position, statement.circle_root, 0, CIRCLE_LOG)
        result = self.stage(line_value, line_alpha, line_x, line_position, statement.line_root,
                            QM_BYTES + (CIRCLE_LOG - 1) * HASH_BYTES, LINE_LOG)
        self.checks.append(self.op("OP_EQUAL", result, statement.final_constant))

    def generate(self, statement):
        self.verify_fri(statement, self.value(statement.query_value), *statement.transcript())
        return self.render(ENTRY, PACKET_BYTES)

    def render(self, word, packet_bytes):
        body = render_assertion_graph(self.graph, self.checks, "stwo-fri-check",
                                      schedule="ordered", input_names=("packet",), fragments=self.fragments)
        entry = f"\n: {word} ( -- script )\n    bsv-empty {packet_bytes} stark-packet-entry stwo-fri-check op-1\n;\n"
        return self.source + body + entry


def accepts(lock, unlock):
    try:
        stack, alt = evaluate(unlock + lock)
    except ScriptError:
        return False
    return stack == [b"\x01"] and not alt


def replay_cases(packet):
    def change(offset):
        return push(packet[:offset] + bytes([packet[offset] ^ 1]) + packet[offset + 1:])

    def noncanonical(offset):
        return push(packet[:offset] + le(P) + packet[offset + 4:])

    return {
        "valid": push(packet),
        "changed_circle_value": change(0),
        "changed_circle_path": change(QM_BYTES),
        "changed_line_value": change(QM_BYTES + 2 * HASH_BYTES),
        "changed_line_path": change(2 * QM_BYTES + 2 * HASH_BYTES),
        "noncanonical_circle_limb": noncanonical(0),
        "noncanonical_line_limb": noncanonical(QM_BYTES + 2 * HASH_BYTES),
        "truncated": push(packet[:-1]),
        "trailing_byte": push(packet + b"\0"),
        "extra_stack_item": push(b"extra") + push(packet),
    }


def check_cases(cases, verify):
    verdicts = {name: verify(unlock) for name, unlock in cases.items()}
    if verdicts != {name: name == "valid" for name in cases}:
        raise ValueError(f"unexpected Script verdicts: {verdicts}")
    return verdicts


def chain_gang_cases(lock, cases):
    parent = Transaction((Input(bytes(32), 0),), (Output(10_000, lock),))
    spend = Transaction((Input(parent.txid_wire(), 0),), (Output(9_000, asm("OP_1")),))
    request = {
        "schema": REQUEST_SCHEMA,
        "parents": [parent.serialize().hex()],
        "utxo_heights": [3],
        "spend_height": 4,
        "activation_height": 10,
    }
    verdicts = {}
    for name, unlock in cases.items():
        candidate = spend.with_script(0, unlock)
        receipt = validate_spend({**request, "transaction_hex": candidate.serialize().hex()})
        expected = "accepted" if name == "valid" else "rejected"
        if receipt["status"] != expected:
            raise ValueError(f"unexpected chain-gang result for {name}: {receipt}")
        verdicts[name] = receipt["status"]
    return {"engine": receipt["engine"], "scope": receipt["scope"],
            "spend_height": receipt["spend_height"], "activation_height": receipt["activation_height"],
            "utxo_heights": receipt["utxo_heights"], "verdicts": verdicts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("generate", "check"))
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    parser.add_argument("--output", type=Path, help="generated Forth path (generate only)")
    parser.add_argument("--unlock-output", type=Path, help="optional push-only Script path (generate only)")
    parser.add_argument("--chain-gang", action="store_true", help="also validate synthetic complete inputs offline")
    args = parser.parse_args()
    if (args.mode == "generate") != (args.output is not None):
        parser.error("--output is required for generate and unavailable for check")
    if args.unlock_output is not None and (args.mode != "generate" or args.unlock_output == args.output):
        parser.error("--unlock-output takes a separate path and requires generate")
    if args.chain_gang and args.mode != "check":
        parser.error("--chain-gang requires check")
    fixture = json.loads(args.fixture.read_bytes())
    statement = Statement.parse(fixture["statement"])
    source = Script().generate(statement)
    if args.mode == "generate":
        if args.unlock_output is not None:
            args.unlock_output.write_bytes(push(witness_packet(fixture["native_proof"], statement)))
        args.output.write_text(source, encoding="utf-8")
        return
    lock = ScriptBuilder(source, source_path=FORTH).emit(ENTRY)
    packet = witness_packet(fixture["native_proof"], statement)
    unlock = push(packet)
    cases = replay_cases(packet)
    report = {
        "profile": PROFILE,
        "engine": "4thGraph development Script evaluator",
        "scope": "Stwo FRI decommitment for a fixed public transcript and query value",
        "lock_bytes": len(lock),
        "lock_sha256": sha256(lock).hexdigest(),
        "packet_bytes": len(packet),
        "unlock_bytes": len(unlock),
        "unlock_sha256": sha256(unlock).hexdigest(),
        "verdicts": check_cases(cases, lambda unlock: accepts(lock, unlock)),
    }
    if args.chain_gang:
        report["chain_gang"] = chain_gang_cases(lock, cases)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
