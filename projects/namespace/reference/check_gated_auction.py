"""Offline construction limits for the first proof-gated V8 auction lock."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from struct import pack
from types import SimpleNamespace

from tx_engine import Context, Script

from check_history_input import (ROOT, TERM_FIXTURE, allocate_path, open_allocated, replay, require,
                                 script, source, sponsor, tx)
from check_settle_groth16 import FIXTURE, gate_parts, IMAGE
from namespace_project.direct_fixed_source import _compile_source
from namespace_project.direct_fixed_delivery import (GATED_OPEN_PARENT_BYTES, MAX_RAW_BYTES,
                                                     free_output, prepare_settle)
from namespace_project.path import PathState, compile_path
from native_history_acceptance import auction, auction_from_open, bid_history
from check_history_v8 import delivery_context, _frame, _seed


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


def check(adapter, output, tools):
    profile = json.loads((ROOT / "reference/fixtures/direct-fixed-experiment/public-profile.json").read_bytes())
    original, records = source("ab")
    # Retain the independently approved context for this negative construction.
    # Rebuilding Path changes the root and Free commitments. Never trust a
    # replacement root supplied by the proof holder.
    opening = (FIXTURE / "open.journal").read_bytes()
    fields, context = commitments(original, records, opening)
    require(fields == opening, "old context disagrees with the approved OPEN")
    check_pair(original, records)
    host = tools / "direct-namespace-fixed"
    binding = (tools / "image-id.bin").read_bytes()
    manifest = json.loads((tools / "manifest.json").read_bytes())
    require(manifest["profile"] == "yns.direct-fixed-provenance-v8-gated"
            and manifest["image_id"] == binding.hex() and binding != IMAGE, "wrong gated build")
    actual_image = subprocess.check_output([host, "image", tools / "direct-namespace-fixed-guest"])
    require(actual_image.strip().decode() == binding.hex(), "guest image mismatch")
    prefix, pairing, finish, _, _ = gate_parts(adapter, adapter.parent, context, image_id=binding)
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

    bids = bid_history(policy, graph[0], opened, gated_v8=True)
    for bid in bids[1::2]:
        print("BID replayed", len(bid.serialize()), bid.txid_wire().hex())
    candidate = prepare_settle(policy, bids[-1].serialize(), graph[0].serialize(), 4,
                               min_fee_sats=5000, max_fee_sats=5000, gated_v8=True).assemble(sponsor)
    replay(candidate, (bids[-1], bids[-1], graph[0]), reject=True)
    print("SETTLE without proof rejected", len(candidate.serialize()))
    layout = SimpleNamespace(_auction=policy, path=compile_path(free_output(policy)))
    public = delivery_context(profile["chain_id"], {"txid": graph[0].txid(), "vout": 0},
                              layout, TERM_FIXTURE, tx, b"ab")

    def event(item):
        return {"transaction_hex": item.serialize().hex()}

    seed = _seed(public, b"ab", tuple(map(event, graph[1:])), event(opened))
    output.mkdir(exist_ok=False)
    (output / "binding").write_bytes(binding)
    (output / "seed").write_bytes(seed + pack("<HB", 0, 0))
    tail = pack("<H", 2) + b"".join(_frame(event(b)) for b in bids[1::2]) + bytes(1)
    (output / "bids").write_bytes(tail)
    (output / "history").write_bytes(seed + tail)
    names = ("root", "path1", "path2", "open", "fund1", "bid1", "fund2", "bid2", "settle-no-proof")
    for name, item in zip(names, [*graph, opened, *bids, candidate], strict=True):
        (output / (name + ".tx")).write_bytes(item.serialize())


    subprocess.run([host, "check", output / "binding", output / "seed", output / "open.journal"],
                   check=True)
    subprocess.run([host, "check-next", output / "binding", output / "open.journal",
                    output / "bids", output / "frontier.journal"], check=True)
    journal = (output / "frontier.journal").read_bytes()
    require(len(journal) == 584 and journal[8:40] == binding
            and journal[104:172] == rebuilt[104:172]
            and journal[180:212] == opened.txid_wire()
            and journal[212:244] == bids[-1].txid_wire(), "different gated frontier")
    actual = sha256(journal[40:104] + journal[136:180] + journal[368:580]).digest()
    require(actual == next_context and actual != context, "unexpected approved context")
    # Run exactly the first Forth assertion, with no fabricated pairing witness.
    marker = script.push(context) + script.asm("OP_EQUALVERIFY")
    require(prefix.count(marker) == 1, "ambiguous context check")
    context_check = prefix[:prefix.index(marker) + len(marker)] + script.asm("OP_2DROP OP_DROP OP_1")
    for role in (0, 1):
        coin = bids[-1].outputs[role]
        image = tx.preimage_forkid(candidate, role, coin.value, policy.auction_code, 0x41)
        require(candidate.inputs[role].script.endswith(script.push(image)), "wrong SETTLE preimage")
        for statement, expected in ((opening, True), (journal, False)):
            stack = script.push(statement) + script.push(image) + script.push(coin.script[2:139])
            vm = Context(script=Script(stack), lock_script=Script(context_check), tx_version=2)
            require(bool(vm.evaluate_core(quiet=True)) == expected, "unexpected context verdict")
    print("native frontier checked, both context assertions reject", actual.hex())


if __name__ == "__main__":
    check(*map(Path, sys.argv[1:]))
