"""Replay a dynamic preflop RaiseTo built as a BSV transaction in WASM."""

import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory

from wasmtime import Instance, Module, Store

from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import FORKID, SIGHASH_NONE, Input, Output, Transaction, compact, preimage_all, preimage_forkid

from check_signed_private_spends import (
    FEE, SCRIPT_EQUAL, SCRIPT_SIGNATURE, SCRIPT_VERIFY, SEATS, SIGNED_SEQUENCE, STAKE,
    Receipt, compile_forth, compile_script as compile_fund, run_plan, signature, source, test_key,
)
from replay_e02_forth import BUILD_INPUTS, PROJECT
from setup_race import check, p2pkh, pubkey

ACTOR = 3
NEXT_ACTOR = 4
TOTALS = (4_000, 5_873, 10_000)
OUTSIDE = (3_999, 10_001)


def compile_action_wasm(cli, source_file, workspace):
    with TemporaryDirectory(dir=workspace) as directory:
        build = Path(directory) / "raise-action"
        run = subprocess.run([cli, "build", str(source_file), "--kind", "wasm", "--output", str(build)],
                             capture_output=True, text=True)
        check(run.returncode == 0, (run.stdout, run.stderr))
        return (build / "contract.wasm").read_bytes()


def run_wasm(cli, source_file, workspace, totals, request):
    code = compile_action_wasm(cli, source_file, workspace)
    store = Store()
    module = Module(store.engine, code)
    exports = Instance(store, module, []).exports(store)
    memory = exports["memory"]
    invoke = exports["raise-to"]
    request_address, result_address = 4096, 8192
    memory.write(store, request, request_address)
    results = {}
    for total in totals:
        length = invoke(store, total, request_address, result_address)
        results[total] = bytes(memory.read(store, result_address, result_address + length))
    check(invoke(store, TOTALS[0], request_address, request_address + 1) == 0,
          "WASM accepted an overlapping output buffer")
    return results, {"sha256": sha256(code).hexdigest(), "bytes": len(code)}


def finish(tx, lock, guard, keys, sponsor, total, *, actor=ACTOR, alleged_preimage=None):
    preimage = preimage_all(tx, 0, STAKE, guard) if alleged_preimage is None else alleged_preimage
    signed = signature(keys[actor], preimage_all(tx, 0, STAKE, lock))
    fee_key = test_key(18)
    fee_script = sponsor.outputs[0].script
    fee_authorization = signature(fee_key, preimage_all(tx, 1, FEE, fee_script)) + push(pubkey(fee_key))
    return tx.with_script(0, push(preimage) + push(total) + signed).with_script(1, fee_authorization)


def accounting(state):
    player = state["seats"][ACTOR]
    return (state["to_call"], state["full_raise"], player["balance"], player["committed"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    sources = PROJECT / "forth"
    keys = tuple(test_key(10 + seat) for seat in range(SEATS))
    public_keys = tuple(pubkey(key) for key in keys)
    escrow = compile_fund(args.cli, "settlement-fund", public_keys)
    setup = source("dynamic raise public funding source", STAKE, b"\x51")
    fund = Transaction((Input(setup.txid_wire(), 0),), (Output(STAKE, escrow),))
    receipt = Receipt(args.cli)
    receipt.check("fund", fund, [(setup, 1000)], 1001)
    totals = (*TOTALS, *OUTSIDE)
    plan = run_plan(args.planner.resolve(), {"fund_txid": fund.txid(),
                    "payout_scripts": [p2pkh(key).hex() for key in keys], "raise_totals": list(totals)})
    outcomes = {outcome["total"]: outcome for outcome in plan["outcomes"]}
    first = outcomes[TOTALS[0]]["state"]
    state_prefix = bytes.fromhex(plan["hand_id"]) + struct.pack("<IBBB", first["seq"], first["street"],
                                                                 first["actor"], first["last_aggressor"])
    check((first["seq"], first["street"], first["actor"], first["last_aggressor"])
          == (1, 0, NEXT_ACTOR, ACTOR), "unexpected reference state or action key")
    state_size = len(state_prefix) + 32
    suffix = b"\x75" + escrow
    prefix = struct.pack("<Q", STAKE) + compact(1 + state_size + len(suffix)) + bytes([state_size])
    check((len(prefix), len(state_prefix), len(suffix)) == (12, 39, 208), "unexpected layout")
    bindings = {**BUILD_INPUTS, "raise-actor": public_keys[ACTOR], "raise-output-prefix": prefix,
                "raise-state-prefix": state_prefix, "raise-output-suffix": suffix,
                "raise-amount-sequence": struct.pack("<QI", STAKE, SIGNED_SEQUENCE)}
    lock = compile_forth(args.cli, sources / "raise-lock.fth", "raise-lock", bindings)
    guard = compile_forth(args.cli, sources / "raise-lock.fth", "raise-guard", bindings)
    check(lock.endswith(b"\xab" + guard), "unexpected BIP143 scriptCode fragment")

    activation = Transaction((Input(fund.txid_wire(), 0),), (Output(STAKE, lock),))
    activation_digest = preimage_all(activation, 0, STAKE, escrow)
    activation = activation.with_script(0, b"\0" + b"".join(signature(key, activation_digest) for key in keys))
    receipt.check("activate", activation, [(fund, 1001)], 1002)
    sponsor = source("dynamic raise public fee sponsor", FEE, p2pkh(test_key(18)))
    action_inputs = (Input(activation.txid_wire(), 0, sequence=SIGNED_SEQUENCE), Input(sponsor.txid_wire(), 0))
    parents = [(activation, 1002), (sponsor, 1000)]
    request = b"".join(item.outpoint() for item in action_inputs) + prefix + state_prefix + suffix
    unsigned, wasm = run_wasm(args.cli, sources / "raise-action.fth", args.workspace, totals, request)
    accepted = {}
    for total in TOTALS:
        tx = Transaction.parse(unsigned[total])
        output = Output(STAKE, push(state_prefix + struct.pack("<QQQQ", *accounting(outcomes[total]["state"]))) + suffix)
        check(tx == Transaction(action_inputs, (output,)), "WASM transaction differs from signed rules and expected inputs")
        spend = finish(tx, lock, guard, keys, sponsor, struct.pack("<Q", total))
        receipt.check(f"raise/{total}", spend, parents, 1003)
        accepted[total] = {"unsigned_hex": unsigned[total].hex(), "txid": spend.txid(),
                           "signed_rules_action": outcomes[total]["action"],
                           "successor": accounting(outcomes[total]["state"])}

    for invalid in OUTSIDE:
        check(not unsigned[invalid] and "error" in outcomes[invalid], "rules and WASM must reject invalid totals")
        successor = struct.pack("<QQqQ", invalid, invalid - 2_000, 10_000 - invalid, invalid)
        tx = Transaction(action_inputs, (Output(STAKE, push(state_prefix + successor) + suffix),))
        spend = finish(tx, lock, guard, keys, sponsor, struct.pack("<Q", invalid))
        receipt.check(f"negative/bypassed-wasm-{invalid}", spend, parents, 1003,
                      expected="rejected", diagnostic=SCRIPT_VERIFY)

    total = TOTALS[1]
    amount_bytes = struct.pack("<Q", total)
    tx = Transaction.parse(unsigned[total])
    good, = tx.outputs
    next_state = bytearray(good.script)
    next_state[1 + len(state_prefix) + 16] ^= 1
    for label, changed, claimed in (
        ("wrong-successor-state", (replace(good, script=bytes(next_state)),), amount_bytes),
        ("wrong-game-balance", (replace(good, value=STAKE - 1),), amount_bytes),
        ("extra-output", (good, Output(1, b"\x51")), amount_bytes),
        ("different-witness-total", (good,), struct.pack("<Q", total + 1)),
    ):
        spend = finish(replace(tx, outputs=changed), lock, guard, keys, sponsor, claimed)
        receipt.check(f"negative/{label}", spend, parents, 1003, expected="rejected", diagnostic=SCRIPT_EQUAL)
    wrong_actor = finish(tx, lock, guard, keys, sponsor, amount_bytes, actor=NEXT_ACTOR)
    receipt.check("negative/wrong-actor", wrong_actor, parents, 1003,
                  expected="rejected", diagnostic=SCRIPT_SIGNATURE)
    no_outputs = FORKID | SIGHASH_NONE
    signature_none = signature(keys[ACTOR], preimage_forkid(tx, 0, STAKE, lock, no_outputs))[:-1] + bytes([no_outputs])
    incorrect_mode = push(preimage_all(tx, 0, STAKE, guard)) + push(amount_bytes) + signature_none
    paid = finish(tx, lock, guard, keys, sponsor, amount_bytes)
    receipt.check("negative/signature-does-not-cover-outputs", paid.with_script(0, incorrect_mode), parents, 1003,
                  expected="rejected", diagnostic=SCRIPT_EQUAL)
    different = Transaction.parse(unsigned[TOTALS[2]])
    wrong_preimage = preimage_all(tx, 0, STAKE, guard)
    transplanted = finish(different, lock, guard, keys, sponsor, amount_bytes, alleged_preimage=wrong_preimage)
    receipt.check("negative/transplanted-preimage", transplanted, parents, 1003,
                  expected="rejected", diagnostic=SCRIPT_SIGNATURE)

    report = {"issue": 405, "profile": "dynamic-opening-raise-v1", "hand_id": plan["hand_id"],
              "execution": {"wasm": "4thg build --kind wasm; Wasmtime raise-to",
                            "script": "4thg build --request -; 4thg validate-spend -"},
              "wasm": wasm, "alternatives": accepted,
              "cases": receipt.cases, "raw_by_txid": receipt.raw}
    args.receipt.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(receipt.cases)} BSV cases; {sum(receipt.times_ms):.1f} ms total validation CLI time")


if __name__ == "__main__":
    main()
