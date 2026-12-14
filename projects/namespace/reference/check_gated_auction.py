"""Offline construction limits for the first proof-gated V8 auction lock."""
from hashlib import sha256
import json
from pathlib import Path
import sys

from tx_engine import Context, Script

from check_history_input import ROOT, allocate_path, issue_open, require, script, source, tx
from check_settle_groth16 import FIXTURE, gate_parts
from namespace_project.direct_fixed_source import _compile_source
from namespace_project.direct_fixed_delivery import MAX_RAW_BYTES


def check(adapter):
    profile = json.loads((ROOT / "reference/fixtures/direct-fixed-experiment/public-profile.json").read_bytes())
    original, records = source("ab")
    # Retain the independently approved context for this negative construction.
    # Rebuilding Path changes the root and Free commitments. Never trust a
    # replacement root supplied by the proof holder.
    opening = (FIXTURE / "open.journal").read_bytes()
    context = sha256(opening[40:104] + opening[136:180] + opening[368:580]).digest()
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
    root = graph[0]
    require(root.txid_wire() != opening[136:168], "expected a new root")
    print("gated-v1", len(policy.auction_code), [len(t.serialize()) for t in graph])
    try:
        issue_open(policy, "ab")
    except ValueError as exc:
        require("bounded actual previous" in str(exc), str(exc))
        require(len(graph[-1].serialize()) > MAX_RAW_BYTES, "unexpected size")
        print("Path exceeds native OPEN predecessor bound")
    else:
        raise ValueError("recheck constructor limits")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
