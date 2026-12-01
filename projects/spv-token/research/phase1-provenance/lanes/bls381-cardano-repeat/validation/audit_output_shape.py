"""Run scoped Script predicates for complete output shape and parent selection.

Inputs are script stack records. The validator's expected hash and outpoint
stand for values already authenticated by the enclosing V. This component
neither supplies that authentication nor constructs settlement transactions.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

from fourthgraph.benchmark.validation import chain_metadata, CONTEXT_PIN
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import Transaction, hash256
from fourthgraph.compiler.lowering import compile_word
from fourthgraph.compiler.source import SourceCompiler
from tx_engine import Context, Script

from audit_parent_statement import MARKER_PREFIX, V_LOCK


def require(test, message):
    if not test:
        raise ValueError(message)


def evaluate(lock, *items):
    machine = Context(script=Script(b"".join(push(item) for item in items)),
                      lock_script=Script(lock), tx_version=2)
    return bool(machine.evaluate(quiet=True) and machine.get_stack().size() == 1
                and machine.get_altstack().size() == 0)


def finish(stack):
    while stack.stack:
        stack.drop()
    stack.num(1)
    return bytes(stack.code)


def output_lock(builder, guard, native_hash, conservation=None):
    slots = ["out0", "change", "out2", "marker", "hashOutputs", "D"]
    if conservation is not None:
        slots = ["in_qty0", "in_qty1", *slots]
    b = builder.Stack(slots)
    b.gather("out0", "change", "out2", "marker")
    b.op("OP_HASH256", 1)
    b.get("hashOutputs")
    b.verifyeq()
    b.push(bytes.fromhex(V_LOCK))
    b.bind("vhash")
    template, offsets = builder.guard_parts(guard)
    for index in (0, 2):
        name = f"out{index}"
        b.get(name)
        b.size_eq(875)
        b.equal((name, 8, 3), bytes.fromhex("fd6003"))
        b.gather((name, 0, 8))
        b.bind(f"outsat{index}")
        b.equal(f"outsat{index}", (2000).to_bytes(8, "little"))
        b.gather((name, 11, 864))
        b.bind(f"outlock{index}")
        builder.canonical_state(b, "out", index, 1, template, offsets, native_hash)

    # The input slot must be empty or contain the exact allowed native TxOut.
    native = builder.Stack(["native"])
    native.get("native")
    native.size_eq(34)
    native.equal(("native", 8, 4), bytes.fromhex("1976a914"))
    native.equal(("native", 32, 2), bytes.fromhex("88ac"))
    native.gather(("native", 9, 25))
    native.op("OP_SHA256", 1)
    native.push(native_hash)
    native.verifyeq()
    require(native.stack == ["native"], "optional branch changes stack layout")
    b.get("change")
    b.emit(asm("OP_SIZE OP_0NOTEQUAL OP_IF") + bytes(native.code) + asm("OP_ENDIF OP_DROP"), 1, 0)

    b.get("D")
    b.size_eq(32)
    b.get("marker")
    b.gather(bytes(8) + b"\x2b" + MARKER_PREFIX, "D")
    b.verifyeq()
    if conservation is not None:
        append_conservation(b, conservation, offsets["qty"])
    return finish(b)


def append_conservation(b, conservation, quantity_offset):
    # These fixed-width input quantities are from the preceding source checks
    # in V; the output quantities come from the actual validated token locks.
    for item in ("in_qty0", "in_qty1"):
        b.get(item)
        b.size_eq(8)
    b.num(2)
    b.num(2)
    for pair in (("in_qty0", "in_qty1"), (("outlock0", quantity_offset, 8), ("outlock2", quantity_offset, 8))):
        for field in pair:
            b.gather(field, b"\0")
            b.op("OP_BIN2NUM", 1)
        b.num(0)
        b.num(0)
    b.emit(conservation, 10, 1)
    b.op("OP_VERIFY", 1, 0)


def parent_lock(builder):
    b = builder.Stack(["parent", "outpoint", "selected"])
    b.get("parent")
    b.size_eq(494)
    b.get("outpoint")
    b.size_eq(36)
    b.hash("parent", double=True)
    b.gather(("outpoint", 0, 32))
    b.verifyeq()
    b.equal(("parent", 0, 5), bytes.fromhex("0200000002"))
    for pos in (41, 155):
        b.equal(("parent", pos, 1), b"\x49")
    b.equal(("parent", 233, 1), b"\x02")
    b.equal(("parent", 490, 4), bytes(4))
    prefix = (b"\x4c\x514GL1\x02" + sha256(b"4thGraph/provenance-lab/rules/v1").digest()
              + sha256(b"4thGraph/provenance-lab/test-asset/v1").digest())
    for pos in (234, 362):
        b.equal(("parent", pos + 8, 1), b"\x77")
        b.equal(("parent", pos + 9, 71), prefix)
        b.equal(("parent", pos + 92, 2), bytes.fromhex("7521"))
        b.equal(("parent", pos + 127, 1), b"\xac")
    b.gather(("outpoint", 32, 4))
    b.push((1).to_bytes(4, "little"))
    b.op("OP_EQUAL", 2)
    b.op("OP_IF", 1, 0)
    on = builder.Stack(b.stack)
    on.equal("selected", ("parent", 362, 128))
    off = builder.Stack(b.stack)
    off.equal(("outpoint", 32, 4), bytes(4))
    off.equal("selected", ("parent", 234, 128))
    require(on.stack == off.stack == b.stack, "vout branches differ")
    b.emit(bytes(on.code) + asm("OP_ELSE") + bytes(off.code) + asm("OP_ENDIF"), 0, 0)
    return finish(b)


def flip(data, at):
    return data[:at] + bytes([data[at] ^ 1]) + data[at + 1:]


def test_outputs(lock, archive):
    cases = {}
    lane = archive / "b-compact"
    for case in ("payment", "payment_changed"):
        tx = Transaction.parse((lane / "node" / f"{case}.bin").read_bytes())
        first, change, last = [output.serialize() for output in tx.outputs]
        opening = json.loads((lane / "openings" / f"{case}.json").read_text())
        d = sha256(bytes.fromhex(opening["business"])).digest()
        marker = bytes(8) + b"\x2b" + MARKER_PREFIX + d
        present = first, change, last, marker
        absent = first, b"", last, marker
        def accepts(parts, expect=None):
            return evaluate(lock, *parts, hash256(b"".join(parts)) if expect is None else expect, d)
        require(accepts(present) and accepts(absent), "supported shape rejected")
        require(accepts((last, change, first, marker)), "two token roles are structurally interchangeable")
        controls = {
            "changed_executable_guard_byte": (flip(first, 874), change, last, marker),
            "wrong_bound_verifier_hash": (first, change, flip(last, 11 + 198), marker),
            "wrong_approved_p2pkh_recipient": (first, flip(change, 12), last, marker),
            "nonminimal_compactsize": (first, change[:8] + b"\xfd\x19\x00" + change[9:], last, marker),
            "token_and_native_slots_swapped": (change, first, last, marker),
            "marker_moved": (first, change, marker, last),
            "marker_statement_changed": (first, change, last, flip(marker, 51)),
            "duplicate_marker_in_tail": (first, change, last, marker + marker),
            "additional_bytes_after_marker": (first, change, last, marker + b"\x00"),
        }
        for name, bad in controls.items():
            require(not accepts(bad), f"accepted asserted output error {name}")
        require(not accepts(absent, hash256(b"".join(present))), "hidden output escaped full hash")
        normalized = (*present[:-1], marker[:-32] + bytes(32))
        require(not accepts(present, hash256(b"".join(normalized))), "normalized marker hash replaced hashOutputs")
        cases[case] = {"with_change": True, "without_change": True, "same_role_token_swap_is_valid_shape": True,
                       "fresh_hash_inert_rejections": list(controls), "omitting_authenticated_change_rejected": True,
                       "normalized_hash_cannot_replace_real_hashOutputs": True}
    return cases


def test_composition(shape, combined, archive, quantity_offset):
    lane = archive / "b-compact"
    fixtures = json.loads((lane / "node/2to2.json").read_text())["transactions"]
    quantities = []
    for name in ("mint_a", "mint_b"):
        producer = Transaction.parse(bytes.fromhex(fixtures[name]))
        quantities.append(producer.outputs[0].script[quantity_offset:quantity_offset+8])
    require([int.from_bytes(q, "little") for q in quantities] == [40, 60], "wrong archived amount slots")

    results = {}
    for case in ("payment", "payment_changed"):
        tx = Transaction.parse((lane / "node" / f"{case}.bin").read_bytes())
        first, change, last = [output.serialize() for output in tx.outputs]
        business = json.loads((lane / "openings" / f"{case}.json").read_text())["business"]
        d = sha256(bytes.fromhex(business)).digest()
        marker = bytes(8) + b"\x2b" + MARKER_PREFIX + d

        def args_for(first_out, native, last_out):
            outs = first_out, native, last_out, marker
            return *outs, hash256(b"".join(outs)), d

        require(evaluate(combined, *quantities, *args_for(first, change, last)), "composition rejected normal amounts")
        require(evaluate(combined, *quantities, *args_for(first, b"", last)), "composition rejected absent change")
        offset = 11 + quantity_offset
        changed = int.from_bytes(last[offset:offset+8], "little") + 1
        inflated = last[:offset] + changed.to_bytes(8, "little") + last[offset+8:]
        require(evaluate(shape, *args_for(first, change, inflated)), "amount test changed the guard template")
        require(not evaluate(combined, *quantities, *args_for(first, change, inflated)),
                "composition did not use the amount in its actual output lock")
        require(not evaluate(combined, *quantities, *args_for(flip(first, 874), change, last)),
                "balanced quantities bypassed the output shape check")
        results[case] = {"with_change": True, "without_change": True,
                         "extra_unit_passed_shape_but_failed_composition": True,
                         "balanced_amounts_with_bad_guard_rejected": True}
    return results


def test_parent(lock, path):
    raw = path.read_bytes()
    tx = Transaction.parse(raw)
    outpoint = tx.txid_wire()
    outputs = [output.serialize() for output in tx.outputs]
    def accepts(index, output, wire=raw, hash_wire=outpoint):
        return evaluate(lock, wire, hash_wire + index.to_bytes(4, "little"), output)
    require(all(accepts(i, output) for i, output in enumerate(outputs)), "real selected vout failed")
    bad_size = flip(raw, 155)
    failures = {
        "vout1_opening_for_vout0": accepts(0, outputs[1]),
        "vout_out_of_range": accepts(2, outputs[0]),
        "wrong_parent_hash": accepts(0, outputs[0], hash_wire=flip(outpoint, 1)),
        "supplied_lock_byte_changed": accepts(1, flip(outputs[1], 127)),
        "input_compactsize_wrong_even_with_its_own_hash": accepts(0, outputs[0], bad_size, hash256(bad_size)),
    }
    require(not any(failures.values()), "inert parent selection error accepted")
    return {"txid": tx.txid(), "raw_bytes": len(raw), "selected_vouts_accepted": [0, 1],
            "selected_txout_bytes": list(map(len, outputs)), "inert_rejections": list(failures)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path("/workspace"))
    parser.add_argument("--groth16-archive", type=Path, default=Path("/tmp/4thgraph-archive-148"))
    args = parser.parse_args()
    root = args.workspace
    require(chain_metadata()["commit"] == CONTEXT_PIN, "unexpected Script interpreter")
    old = root / "spv-token-b-direct-enforced"
    sys.path[:0] = [str(old / "script"), str(args.groth16_archive / "projects/groth16/reference"),
                    str(args.groth16_archive)]
    import integrated
    arc = root / "spv-token-slim-confirm"
    policy = json.loads((arc / "b-compact/node/approved-policy.json").read_text())
    guard = old / "token_guard.json"
    native = bytes.fromhex(policy["native_lock_sha256"])
    lock = output_lock(integrated, guard, native)
    source = root / "spv-token-flexible-parallel/c/conserve.fth"
    words = SourceCompiler(source.read_text(), source_path=source).words
    arithmetic = compile_word(words["conserve-four"], "stack", spend_entry=True).script
    combined = output_lock(integrated, guard, native, arithmetic)
    _, offsets = integrated.guard_parts(guard)
    select = parent_lock(integrated)
    parent = root / "spv-token-recursive-handoff/cardano/mixed-fixture/join.bin"
    print(json.dumps({"scope": "standalone pinned Script VM, no new signed transaction",
                      "chain_gang": CONTEXT_PIN, "output_shape_script_bytes": len(lock),
                      "output_shape": test_outputs(lock, arc), "parent_selection_script_bytes": len(select),
                      "parent_selection": test_parent(select, parent),
                      "composition": {"shape_and_conservation_bytes": len(combined),
                                      "conservation_component_bytes": len(arithmetic),
                                      "input_quantities": "scoped to quantities already checked by the preceding V source checks",
                                      "cases": test_composition(lock, combined, arc, offsets["qty"])}}, indent=2))


if __name__ == "__main__":
    main()
