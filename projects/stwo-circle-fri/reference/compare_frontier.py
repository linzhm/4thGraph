"""Replay all native first-layer FRI openings with independent and shared paths."""

import argparse
from functools import lru_cache
from hashlib import blake2s, sha256
import json
from pathlib import Path

from compare_auth import AuthCompiler, FORTH, HASH_BYTES, LEAF_BYTES, M31, engine_check, le
from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import asm, push
from fourthgraph.compiler.script.builder import ScriptBuilder


def layers(positions, depth):
    """Canonical ascending parents and their missing children, bottom up."""
    level = set(positions)
    for _ in range(depth):
        parents = sorted({index >> 1 for index in level})
        missing = tuple(child for p in parents for child in (2 * p, 2 * p + 1) if child not in level)
        yield parents, missing
        level = set(parents)


def packet_shape(depth, report):
    queries = report["query_positions"]
    if (type(queries) is not list or not queries or
        any(type(q) is not int or not 0 <= q < 1 << depth for q in queries) or
        queries != sorted(set(queries))):
        raise ValueError("queries must be unique, ascending native positions")
    opened = sorted({pair for q in queries for pair in (q & ~1, q | 1)})
    entries = report["rows"]
    if [entry[0] for entry in entries] != opened:
        raise ValueError("rows must exactly cover sorted fold-step-one openings")
    rows = []
    for _, limbs in entries:
        if len(limbs) != 4 or any(type(x) is not int or not 0 <= x < M31 for x in limbs):
            raise ValueError("noncanonical M31 row")
        rows.append(b"".join(map(le, limbs)))

    root = bytes.fromhex(report["root"])
    siblings = tuple(bytes.fromhex(x) for x in report["hash_witness"])
    if len(root) != HASH_BYTES or any(len(s) != HASH_BYTES for s in siblings):
        raise ValueError("root and witness digests require 32 bytes")

    witness = iter(siblings)
    level_hashes = {index: blake2s(row).digest() for index, row in zip(opened, rows, strict=True)}
    known = []
    for parents, missing in layers(opened, depth):
        try:
            level_hashes.update({index: next(witness) for index in missing})
        except StopIteration as exc:
            raise ValueError("frontier is truncated") from exc
        known.append(level_hashes)
        level_hashes = {p: blake2s(level_hashes[2 * p] + level_hashes[2 * p + 1]).digest()
                        for p in parents}
    if next(witness, None) is not None:
        raise ValueError("trailing frontier hashes")
    if level_hashes != {0: root}:
        raise ValueError("native first-layer openings do not match the root")
    return root, opened, rows, siblings, known


@lru_cache(maxsize=8)
def blake_kernel(size, fused_additions=False, truncate_additions=False, window_rotations=False):
    """Lower each BLAKE2s width once and reuse its Forth-derived Script bytes."""
    compiler = AuthCompiler(fused_additions=fused_additions, truncate_additions=truncate_additions,
                            window_rotations=window_rotations)
    digest = compiler.blake2s(compiler.packet, size)
    return compiler.graph.emit([digest], compact=True)


class FrontierCompiler(AuthCompiler):
    def __init__(self, *, fused_additions=False, optimize_layout=False, truncate_additions=False, window_rotations=False):
        super().__init__(fused_additions=fused_additions, truncate_additions=truncate_additions,
                        window_rotations=window_rotations)
        self.optimize_layout = optimize_layout

    def digest(self, value, size):
        kernel = blake_kernel(size, self.fused_additions, self.truncate_additions, self.window_rotations)
        return self.graph.define(kernel, (value,))

    def node(self, left, right):
        return self.digest(self.op("OP_CAT", left, right), 2 * HASH_BYTES)

    def row(self, offset):
        data = self.graph.packet_slice(self.packet, offset, LEAF_BYTES)
        for i in range(0, LEAF_BYTES, 4):
            limb = self.graph.packet_slice(data, i, 4)
            self.checks.append(self.op("OP_LESSTHAN", self.fragment("stark-le-unsigned", limb), M31))
        return self.digest(data, LEAF_BYTES)

    def fence(self, packet_bytes):
        entry = (f"\n: stwo-frontier-packet ( -- script )\n"
                 f"    bsv-empty {packet_bytes} stark-packet-entry\n;\n")
        return ScriptBuilder(self.source + entry, source_path=FORTH).emit("stwo-frontier-packet")

    def build(self, root, opened, depth, *, shared):
        cells = {index: self.row(i * LEAF_BYTES) for i, index in enumerate(opened)}
        offset = len(opened) * LEAF_BYTES

        def witness():
            nonlocal offset
            value = self.graph.packet_slice(self.packet, offset, HASH_BYTES)
            offset += HASH_BYTES
            return value

        if shared:
            for parents, missing in layers(opened, depth):
                cells.update({index: witness() for index in missing})
                cells = {p: self.node(cells[2 * p], cells[2 * p + 1]) for p in parents}
            self.checks.append(self.op("OP_EQUAL", cells[0], root))
        else:
            for index, leaf in cells.items():
                value = leaf
                for _ in range(depth):
                    sibling = witness()
                    value = self.node(sibling, value) if index & 1 else self.node(value, sibling)
                    index >>= 1
                self.checks.append(self.op("OP_EQUAL", value, root))
        body = self.graph.emit_assertions(self.checks, compact=True, optimize=self.optimize_layout)
        return self.fence(offset) + body + asm("OP_1"), offset


def independent_path(opened, known):
    return b"".join(level[(leaf >> shift) ^ 1]
                    for leaf in opened for shift, level in enumerate(known))


def run_local(lock, packet, *, observe):
    peak = [0, 0, 0]

    def record(main, alt):
        peak[0] = max(peak[0], len(main))
        peak[1] = max(peak[1], len(alt))
        peak[2] = max(peak[2], sum(map(len, main)) + sum(map(len, alt)))
    try:
        stack, alt = evaluate(push(packet) + lock, observe_stack=record if observe else None)
    except ScriptError:
        return False, peak
    return stack == [b"\x01"] and not alt, peak


def fixed_frontiers(native):
    depth = native["query_log_size"]
    if (depth != 10 or native["queries"] != 32 or native["trace_log_size"] != 8 or
        native["log_blowup"] != 2 or native["pow_bits"] != 16 or len(native["cases"]) != 2):
        raise ValueError("use the unchanged two-case fixed native profile")
    inputs = []
    for case in native["cases"]:
        frontier = packet_shape(depth, case["first_layer_frontier"])
        _, opened, _, siblings, _ = frontier
        if (len(opened) != case["trees"][2]["opened_leaves"] or
            len(siblings) != case["trees"][2]["native_frontier_hashes"]):
            raise ValueError("Script shape differs from the full native first-layer opening")
        inputs.append(frontier)
    return depth, inputs


def benchmark(native, *, chain_gang=False):
    depth, inputs = fixed_frontiers(native)
    results = []
    for n, (root, opened, rows, siblings, known) in enumerate(inputs):
        other_first_row = inputs[1 - n][2][0]
        if other_first_row == rows[0]:
            raise ValueError("same-shape control requires a different native row")
        result = {"native_root": root.hex(), "opened_leaves": len(opened), "native_hashes": len(siblings)}
        for name, shared in (("shared_frontier", True), ("independent_paths", False)):
            payload = b"".join(rows) + (b"".join(siblings) if shared else independent_path(opened, known))
            control = other_first_row + payload[LEAF_BYTES:]
            lock, packet_bytes = FrontierCompiler().build(root, opened, depth, shared=shared)
            assert packet_bytes == len(payload)
            accepted, peak = run_local(lock, payload, observe=True)
            rejected, _ = run_local(lock, control, observe=False)
            if not accepted or rejected:
                raise ValueError(f"unexpected local Script verdicts for {n}:{name}")
            result[name] = {
                "lock_bytes": len(lock), "unlock_bytes": len(push(payload)),
                "lock_sha256": sha256(lock).hexdigest(), "unlock_sha256": sha256(push(payload)).hexdigest(),
                "peak_main_items": peak[0], "peak_alt_items": peak[1], "peak_stack_payload_bytes": peak[2],
                "matching": "accept", "exchanged_row": "reject",
            }
            if chain_gang:
                replay = engine_check(lock, payload, control)
                for receipt in replay.values():
                    receipt["exchanged_row"] = receipt.pop("other_commitment")
                result[name]["chain_gang"] = replay
        assert result["shared_frontier"]["lock_bytes"] < result["independent_paths"]["lock_bytes"]
        results.append(result)
    return {"scope": "complete first-layer Merkle opening, fixed query positions only", "cases": results}


def prefix_budget(native, limit):
    """Measure the first crossing for sorted native prefixes, never a reduced verifier."""
    depth = native["query_log_size"]
    results = []
    for index, case in enumerate(native["cases"]):
        root, opened, rows, _, known = packet_shape(depth, case["first_layer_frontier"])
        previous = None
        for count in range(4, len(opened) + 1, 2):
            prefix = opened[:count]
            hashes = (known[level][j] for level, (_, missing) in enumerate(layers(prefix, depth))
                      for j in missing)
            packet = b"".join(rows[:count]) + b"".join(hashes)
            lock, packet_bytes = FrontierCompiler().build(root, prefix, depth, shared=True)
            assert len(packet) == packet_bytes
            row = {"leaves": count, "lock_bytes": len(lock), "unlock_bytes": len(push(packet))}
            if len(lock) > limit:
                break
            previous = (lock, packet, row)
        else:
            row = None
        peak = None
        if previous is not None:
            accepted, peak = run_local(previous[0], previous[1], observe=True)
            if not accepted:
                raise ValueError("matching prefix opening did not reach its native root")
            peak = peak[0]
        results.append({
            "case": index, "last_fitting_sorted_prefix": previous[2] if previous else None,
            "next_prefix": row, "last_fitting_peak_main_items": peak,
        })
    return {"lock_budget_bytes": limit, "scope": "sorted-prefix sizing only", "cases": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native_report", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--chain-gang", action="store_true")
    mode.add_argument("--prefix-budget", type=int, help="measure the first crossing of a diagnostic lock-byte budget")
    args = parser.parse_args()
    native = json.loads(args.native_report.read_text())
    if args.prefix_budget is not None:
        if args.prefix_budget <= 0:
            parser.error("--prefix-budget must be positive")
        result = prefix_budget(native, args.prefix_budget)
    else:
        result = benchmark(native, chain_gang=args.chain_gang)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
