"""Reconstruct the six committed Flop proof outputs from a repeat description."""

import argparse
from dataclasses import replace
import gzip
from hashlib import sha256
import json
from pathlib import Path
import struct

from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Output, Transaction, compact, preimage_all

from check_funded_flop import fees
from check_preflop_actions import STATE_END, STATE_START
from check_reveal_script import bindings as reveal_bindings
from check_sharded_flop import POLICY_BYTES
from check_signed_private_spends import (
    FEE, SCRIPT_EQUAL, SCRIPT_SIGNATURE, SIGNED_SEQUENCE,
    Receipt, compile_forth, signature, source, test_key,
)
from replay_e02_forth import PROJECT
from setup_race import check, pubkey

VERSION = PROJECT / "versions" / "tx-actions-v1"
TEMPLATE = PROJECT / "forth" / "flop-template-compression.fth"
RUN_COPIES = 36
REPEAT = 256
PAIRED_WINDOWS_LOCK = "paired-windows-lock.fth"


def proof_repetitions(source):
    return 128 if source is not None and source.name == PAIRED_WINDOWS_LOCK else REPEAT


def archived_layout():
    report = json.loads((VERSION / "sharded-flop.json").read_bytes())
    raw = (VERSION / "sharded-flop.raw.json.gz").read_bytes()
    check(sha256(raw).hexdigest() == report["raw_sha256"], "wrong archived Flop transactions")
    transactions = json.loads(gzip.decompress(raw))
    variant = next(layout for layout in report["variants"] if layout["width"] == 3)
    activate = Transaction.parse(bytes.fromhex(transactions[variant["activation"]]))
    states = {}
    for branch in variant["branches"]:
        txid, index = branch["flop_parent"].split(":")
        parent = Transaction.parse(bytes.fromhex(transactions[txid]))
        states[branch["total"]] = parent.outputs[int(index)].script[STATE_START:STATE_END]
    return activate, states


def pack_description(outputs, atom, runs=RUN_COPIES, *, repetitions=REPEAT):
    game = outputs[0]
    offset = 8 + len(compact(len(game.script))) + STATE_START
    check(offset == 13, "unexpected state offset")
    zero_state = game.script[:STATE_START] + bytes(100) + game.script[STATE_END:]
    normalized = (replace(game, script=zero_state), *outputs[1:])
    serialized = b"".join(output.serialize() for output in normalized)
    fragments = serialized.split(atom * repetitions)
    check(len(fragments) == runs + 1, ("expected one repeat node per joint multiplication", len(fragments)))
    return b"".join(struct.pack("<I", len(fragment)) + fragment for fragment in fragments)


def sign(tx, parent, sponsor, guard, state, description, *, alleged=None):
    preimage = alleged if alleged is not None else preimage_all(tx, 0, parent.outputs[0].value, guard)
    game_witness = push(preimage) + push(tx.inputs[1].outpoint()) + push(state) + push(description)
    fee_preimage = preimage_all(tx, 1, FEE, sponsor.outputs[0].script)
    fee_key = test_key(18)
    return tx.with_script(0, game_witness).with_script(1, signature(fee_key, fee_preimage) + push(pubkey(fee_key)))


def reject_mutations(receipt, unsigned, parent, sponsor, guard, state, description):
    checks = (
        ("wrong-description", unsigned, state, description[:-1] + bytes([description[-1] ^ 1]), None, SCRIPT_EQUAL),
        ("wrong-state", unsigned, bytes([state[0] ^ 1]) + state[1:], description, None, SCRIPT_EQUAL),
        ("changed-proof-code", replace(unsigned, outputs=(
            *unsigned.outputs[:-1], replace(unsigned.outputs[-1], script=unsigned.outputs[-1].script + b"\x61"),
        )), state, description, None, SCRIPT_EQUAL),
        ("swapped-proof-outputs", replace(unsigned, outputs=(
            unsigned.outputs[0], unsigned.outputs[2], unsigned.outputs[1], *unsigned.outputs[3:],
        )), state, description, None, SCRIPT_EQUAL),
    )
    changed_amount = replace(unsigned, outputs=(
        replace(unsigned.outputs[0], value=unsigned.outputs[0].value - 1), *unsigned.outputs[1:],
    ))
    stale = preimage_all(unsigned, 0, parent.outputs[0].value, guard)
    checks += (("forged-preimage", changed_amount, state, description, stale, SCRIPT_SIGNATURE),)
    for name, tx, candidate_state, encoding, claimed, diagnostic in checks:
        spend = sign(tx, parent, sponsor, guard, candidate_state, encoding, alleged=claimed)
        receipt.check(f"reject/{name}", spend, [(parent, 1001), (sponsor, 1000)], 1002,
                      expected="rejected", diagnostic=diagnostic)


def prepare(receipt, total, activate, state, description, common):
    bind = {**common, "flop-prepared-state-hash": sha256(state).digest()}
    lock = compile_forth(receipt.cli, TEMPLATE, "flop-template-preparer", bind)
    guard = compile_forth(receipt.cli, TEMPLATE, "flop-template-output-guard", bind)
    check(lock.endswith(b"\xab" + guard), "wrong compressed preparer signature suffix")
    amount = sum(output.value for output in activate.outputs)
    seed = source(f"funded compression fixture {total}", amount, b"\x51")
    parent = Transaction((Input(seed.txid_wire(), 0),), (Output(amount, lock),))
    receipt.check(f"{total}/fund", parent, [(seed, 1000)], 1001)
    sponsor = fees(f"template-compression/{total}")
    game = activate.outputs[0]
    patched = game.script[:STATE_START] + state + game.script[STATE_END:]
    outputs = (replace(game, script=patched), *activate.outputs[1:])
    inputs = (Input(parent.txid_wire(), 0, sequence=SIGNED_SEQUENCE), Input(sponsor.txid_wire(), 0))
    candidate = Transaction(inputs, outputs)
    spend = sign(candidate, parent, sponsor, guard, state, description)
    receipt.check(f"{total}/prepare", spend, [(parent, 1001), (sponsor, 1000)], 1002)
    size = len(spend.inputs[0].script)
    check(size < POLICY_BYTES and all(len(o.script) < POLICY_BYTES for o in spend.outputs), ("script budget", size))
    if total == 5_873:
        reject_mutations(receipt, candidate, parent, sponsor, guard, state, description)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    activate, states = archived_layout()
    reveal = json.loads((VERSION / "reveal.json").read_bytes())["statement"]
    params = reveal_bindings(reveal, reveal["samples"][0])
    value = sum(output.value for output in activate.outputs)
    common = {**params, "flop-output-description-hash": bytes(32), "flop-prepared-state-hash": bytes(32),
              "flop-prepare-amount-sequence": struct.pack("<QI", value, SIGNED_SEQUENCE)}
    atom = compile_forth(args.cli, TEMPLATE, "flop-repeated-atom", common)
    description = pack_description(activate.outputs, atom)
    common["flop-output-description-hash"] = sha256(description).digest()
    receipt = Receipt(args.cli)
    for total, state in states.items():
        prepare(receipt, total, activate, state, description, common)
    report = {"issue": 405, "profile": "flop-output-repeat-description-v1", "baseline_activate": activate.txid(),
              "atom_bytes": len(atom), "repetitions_per_run": REPEAT, "run_count": RUN_COPIES,
              "expanded_output_bytes": sum(len(o.serialize()) for o in activate.outputs),
              "description_bytes": len(description), "description_sha256": sha256(description).hexdigest(),
              "script_budget_bytes": POLICY_BYTES, "cases": receipt.cases}
    args.receipt.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(receipt.cases)} chain-gang cases; output description {len(description)} bytes")


if __name__ == "__main__":
    main()
