"""Offline construction limits for the first proof-gated V8 auction lock."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys

from tx_engine import Context, Script

from check_history_input import ROOT, allocate_path, open_allocated, require, script, source, tx
from check_settle_groth16 import FIXTURE, gate_parts
from namespace_project.direct_fixed_source import _compile_source
from namespace_project.direct_fixed_delivery import GATED_OPEN_PARENT_BYTES, MAX_RAW_BYTES, free_output
from namespace_project.path import PathState, compile_path
from native_history_acceptance import auction, auction_from_open


def commitments(policy, graph, opening):
    """Reconstruct the context fields that depend on the auction bytecode."""
    root, first, second = graph[:3]
    free = free_output(policy)
    path = compile_path(free)
    require(root.outputs[0] == path.path(PathState()), "unexpected root output")
    free_hash = tx.hash256(free.serialize())
    require(script.push(free_hash) in path.code, "missing Free commitment")
    for allocation in (first, second):
        require(all(part.count(policy.auction_code) == 1 for part in
                    (allocation.inputs[0].script, allocation.outputs[0].script)), "wrong code copies")
        require(allocation.outputs[0] == free, "wrong Free")
    fields = bytearray(opening)
    fields[104:136] = sha256(policy.auction_code).digest()
    fields[136:172] = tx.Input(root.txid_wire(), 0).outpoint()
    fields[404:436] = sha256(path.code).digest()
    fields[468:504] = tx.Input(second.txid_wire(), 0).outpoint()
    fields[548:580] = free_hash
    context = sha256(fields[40:104] + fields[136:180] + fields[368:580]).digest()
    return fields, context


def check_pair(policy, records):
    bids, settle = auction(policy, records)
    tip = bids[-1]
    journal = (FIXTURE / "frontier.journal").read_bytes()
    require(tip.txid_wire() == journal[212:244], "different final BID")
    require(settle.inputs[2].outpoint() == tx.Input(records[0].txid_wire(), 4).outpoint(),
            "unexpected funding outpoint")
    expected = tx.hash256(b"".join(item.outpoint() for item in settle.inputs))
    extra = replace(settle, inputs=settle.inputs + (tx.Input(records[0].txid_wire(), 5),))
    for role in (0, 1):
        coin = tip.outputs[role]

        def image(spend):
            return tx.preimage_forkid(spend, role, coin.value, policy.auction_code, 0x41)

        original = image(settle)
        require(original[4:36] == expected and original[68:104] == tx.Input(tip.txid_wire(), role).outpoint(),
                "wrong native pair")
        require(original[104:-52] == tx.blob(policy.auction_code), "unexpected ScriptCode")
        require(image(extra)[4:36] != expected, "fourth input retained hashPrevouts")
        # Only compare serialization. An altered scriptSig has no spend verdict.
        changed = settle.with_script(2, b"")
        require(image(changed) == original and changed.txid_wire() != settle.txid_wire(),
                "unexpected funding witness binding")
    print("SETTLE", settle.txid(), "hashPrevouts", expected.hex())


def check(adapter):
    profile = json.loads((ROOT / "reference/fixtures/direct-fixed-experiment/public-profile.json").read_bytes())
    original, records = source("ab")
    # Retain the independently approved context for this negative construction.
    # Rebuilding Path changes the root and Free commitments. Never trust a
    # replacement root supplied by the proof holder.
    opening = (FIXTURE / "open.journal").read_bytes()
    fields, context = commitments(original, records, opening)
    require(fields == opening, "old context disagrees with the approved OPEN")
    check_pair(original, records)
    prefix, pairing, finish, _, _ = gate_parts(adapter, adapter.parent, context)
    # witness journal funding payload state | ALL
    save = script.asm("OP_FROMALTSTACK OP_DUP OP_TOALTSTACK OP_SWAP OP_DUP OP_TOALTSTACK "
                      "OP_2 OP_ROLL OP_TOALTSTACK OP_2 OP_ROLL OP_TOALTSTACK")
    restore = script.asm("OP_VERIFY OP_FROMALTSTACK OP_FROMALTSTACK OP_FROMALTSTACK")
    gate = save + prefix + pairing + finish + restore
    # Exercise the actual gate at its entry stack with no proof items.
    opened, settled = records[-2:]
    for role in (0, 1):
        coin = opened.outputs[role]
        image = tx.preimage_forkid(settled, role, coin.value, original.auction_code, 0x41)
        stack = (script.push(image) + script.asm("OP_TOALTSTACK")
                 + script.push(settled.inputs[2].outpoint()) + script.push(b"")
                 + script.push(coin.script[2:139]))
        require(not Context(script=Script(stack + gate)).evaluate_core(quiet=True), "missing proof accepted")
    policy = _compile_source(bytes.fromhex(profile["chain_id"]), original.prefix_payees,
                             original.price_floor, gate)
    require(policy.lease_code == original.lease_code, "changed Lease rules")
    graph = allocate_path(policy, "ab")
    rebuilt, next_context = commitments(policy, graph, opening)
    for name, start, end in (("auction", 104, 136), ("root", 136, 172), ("path", 404, 436),
                             ("free-outpoint", 468, 504), ("free-output", 548, 580)):
        require(rebuilt[start:end] != opening[start:end], f"unchanged {name}")
        print(name, opening[start:end].hex(), rebuilt[start:end].hex())
    require(context != next_context, "stale context accepted")
    require(policy.auction_code.count(script.push(context)) == 1, "missing context pin")
    print("context", context.hex(), next_context.hex())
    print("gated-v1", len(policy.auction_code), [len(t.serialize()) for t in graph])
    require(MAX_RAW_BYTES < len(graph[-1].serialize()) <= GATED_OPEN_PARENT_BYTES, "unexpected size")
    for index, limit in ((None, None), (-1, GATED_OPEN_PARENT_BYTES), (0, MAX_RAW_BYTES)):
        candidate = list(graph)
        if index is not None:
            item = graph[index]
            padding = limit + 1 - len(item.serialize())
            candidate[index] = replace(item, outputs=(*item.outputs, tx.Output(0, bytes(padding - 13))))
            require(len(candidate[index].serialize()) == limit + 1, "wrong guard fixture size")
        try:
            open_allocated(policy, "ab", candidate, gated_v8=index is not None)
        except ValueError as exc:
            require("bounded actual previous" in str(exc), str(exc))
        else:
            raise ValueError("OPEN accepted oversized transaction")
    opened = open_allocated(policy, "ab", graph, gated_v8=True)
    print("OPEN replayed", len(opened.serialize()))
    try:
        auction_from_open(policy, graph[0], opened)
    except ValueError as exc:
        require("bounded actual previous" in str(exc), str(exc))
        print("BID predecessor bound", exc)
    else:
        raise ValueError("recheck BID constructor limits")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
