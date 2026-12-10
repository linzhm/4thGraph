"""Test whether publishing complete duty material in a consumed coinbase gives a safe window."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils

from fourthgraph import PROJECT_VERSION
from fourthgraph.bsv.script import encode_num, push
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA
from fourthgraph.bsv.transaction import Input, Output, Transaction, hash256, preimage_all
from fourthgraph.compiler.script.builder import ScriptBuilder

from check_active_duty_window import (
    COINBASE_MATURITY, DUTY_CONFIRMATIONS, MINIMUM_RESPONSE_BLOCKS, replay, require, response_blocks,
)

POKER = Path(__file__).resolve().parents[1]
SOURCE = POKER / "forth" / "material-ticket.fth"
sys.path.insert(0, str(POKER / "versions" / "reference-h1" / "experiments"))

from e02_covenant import public_checksig
from setup_race import ORDER, p2pkh, pubkey

STAKE = 90_000
TICKET = 2_000
DOMAIN = b"poker-duty-v1\0"
MATERIAL = b"public-material-for-duty-1"
SEQUENCE = 0xFFFFFFFF
SCRIPT_EQUAL = "Error evaluating the script `OP_EQUALVERIFY operands are not equal`"
FIRST_HEIGHT = 1100
REPLACEMENT_HEIGHT = 1101
FUND_HEIGHT = 1098


def ticket_transaction(height, duty, material=MATERIAL):
    height_bytes = encode_num(height)
    require(len(height_bytes) == 2, "this fixed fixture requires a two-byte coinbase height")
    coinbase = Input(bytes(32), 0xFFFFFFFF, push(height_bytes) + push(b"x"))
    data = b"\x00\x6a" + push(DOMAIN + duty + material)
    return Transaction((coinbase,), (Output(0, data), Output(TICKET, b"\x51")), version=1)


def build_lock(payouts, response_key):
    # Build the two exact wire slices on either side of the current prevout.
    marker = bytes(range(36))
    sample = ticket_transaction(FIRST_HEIGHT, marker).serialize()
    prefix = sample[:42]
    before_duty, after_duty = sample[47:].split(marker, 1)
    require((len(prefix), len(before_duty), len(after_duty)) == (42, 32, 40),
            "coinbase layout differs from the Forth fixture")
    tail = (STAKE.to_bytes(8, "little") + SEQUENCE.to_bytes(4, "little")
            + hash256(b"".join(output.serialize() for output in payouts)) + bytes(4) + b"\x41\x00\x00\x00")
    builder = ScriptBuilder.from_file(SOURCE, bindings={
        "ticket-prefix": prefix, "material-prefix": before_duty, "material-suffix": after_duty,
        "response-pubkey": pubkey(response_key), "payout-tail": tail,
    })
    return builder.emit("material-ticket-begin") + public_checksig() + builder.emit("material-ticket-finish")


def response_signature(key, digest):
    # RFC6979 and low-S keep the signed fixture byte-for-byte reproducible.
    method = ec.ECDSA(utils.Prehashed(hashes.SHA256()), deterministic_signing=True)
    r, s = utils.decode_dss_signature(key.sign(digest, method))
    return utils.encode_dss_signature(r, min(s, ORDER - s)) + b"\x41"


def verify_scripts():
    response_key, wrong_key, payee = [ec.derive_private_key(i, ec.SECP256K1()) for i in (1, 2, 3)]
    payouts = (Output(STAKE, p2pkh(payee)),)
    lock = build_lock(payouts, response_key)
    seed = Transaction((Input(sha256(b"material ticket fixture seed").digest(), 0),),
                       (Output(STAKE + 1_000, b"\x51"),))
    state = Transaction((Input(seed.txid_wire(), 0),), (Output(STAKE, lock),))
    duty = Input(state.txid_wire(), 0)
    initial = ticket_transaction(FIRST_HEIGHT, duty.outpoint())
    replacement = ticket_transaction(REPLACEMENT_HEIGHT, duty.outpoint())
    wrong_duty = ticket_transaction(FIRST_HEIGHT, bytes(36))
    wrong_material = ticket_transaction(FIRST_HEIGHT, duty.outpoint(), b"x" + MATERIAL[1:])
    missing_material = ticket_transaction(FIRST_HEIGHT, duty.outpoint(), b"")

    def signed_response(signer):
        spend = Transaction((duty,), (Output(STAKE - 1_000, p2pkh(response_key)),))
        preimage = preimage_all(spend, 0, STAKE, lock)
        return spend.with_script(0, push(response_signature(signer, hash256(preimage))) + b"\x51")

    def default(ticket, outputs=payouts, *, provided=None):
        spend = Transaction((duty, Input(ticket.txid_wire(), 1)), outputs)
        preimage = preimage_all(spend, 0, STAKE, lock)
        supplied = ticket if provided is None else provided
        return spend.with_script(0, push(preimage) + push(supplied.serialize()) + b"\x00")

    raw = {}
    checks = {}

    def add(name, spend, parents, heights, height, expected="accepted", diagnostic=None):
        for tx in (spend, *parents):
            raw[tx.txid()] = tx.serialize().hex()
        request = {
            "schema": REQUEST_SCHEMA, "transaction_hex": raw[spend.txid()],
            "parents": [raw[tx.txid()] for tx in parents], "utxo_heights": heights,
            "spend_height": height, "activation_height": 2,
        }
        checks[name] = {
            "transaction": spend.txid(), "supplied_parents": [tx.txid() for tx in parents],
            "supplied_creation_heights": heights, "supplied_spend_height": height,
            **replay(request, expected, diagnostic),
        }

    first_default = default(initial)
    replacement_default = default(replacement)
    add("fund_duty", state, [seed], [1000], FUND_HEIGHT)
    add("signed_response", signed_response(response_key), [state], [FUND_HEIGHT], 1102)
    add("wrong_response_key", signed_response(wrong_key), [state], [FUND_HEIGHT], 1102,
        "rejected", "Error evaluating the script `Top of stack is false`")
    add("first_default_before_maturity", first_default, [state, initial], [FUND_HEIGHT, FIRST_HEIGHT], 1199)
    add("first_default_at_maturity", first_default, [state, initial], [FUND_HEIGHT, FIRST_HEIGHT], 1200)
    add("replacement_before_maturity", replacement_default, [state, replacement],
        [FUND_HEIGHT, REPLACEMENT_HEIGHT], 1200)
    add("replacement_at_maturity", replacement_default, [state, replacement],
        [FUND_HEIGHT, REPLACEMENT_HEIGHT], 1201)
    add("same_default_with_late_duty_parent", first_default, [state, initial], [1200, FIRST_HEIGHT], 1200)
    add("original_ticket_absent_after_reorg", first_default, [state, replacement], [FUND_HEIGHT, FIRST_HEIGHT], 1200,
        "request_error", "input 1 has no matching parent output")
    for name, ticket in (("wrong_duty", wrong_duty), ("wrong_material", wrong_material),
                         ("missing_material", missing_material)):
        add(name, default(ticket), [state, ticket], [FUND_HEIGHT, FIRST_HEIGHT], 1200, "rejected", SCRIPT_EQUAL)
    add("different_actual_ticket_input", default(replacement, provided=initial), [state, replacement],
        [FUND_HEIGHT, REPLACEMENT_HEIGHT], 1201, "rejected", SCRIPT_EQUAL)
    redirected = (Output(STAKE, p2pkh(wrong_key)),)
    add("changed_payout", default(initial, redirected), [state, initial],
        [FUND_HEIGHT, FIRST_HEIGHT], 1200, "rejected", SCRIPT_EQUAL)
    require(checks["first_default_at_maturity"]["transaction"] == checks["same_default_with_late_duty_parent"]["transaction"],
            "the late-duty comparison must use the exact same Default transaction")
    return checks, raw, {
        "duty_outpoint": f"{state.txid()}:0", "first_ticket_outpoint": f"{initial.txid()}:1",
        "replacement_ticket_outpoint": f"{replacement.txid()}:1", "script_bytes": len(lock),
        "duty_sat": STAKE, "ticket_sat": TICKET, "material_public_hex": MATERIAL.hex(),
        "material_sha256": sha256(MATERIAL).hexdigest(), "locking_script_sha256": sha256(lock).hexdigest(),
    }


def assess(view_height, duty_height, ticket_height, material_height):
    """Classify the model's active UTXO facts. The Script cannot read these observations."""
    if duty_height is None or ticket_height is None:
        return {"verdict": "active_input_absent"}
    if material_height is None or material_height > view_height:
        return {"verdict": "material_not_ready"}
    start = max(duty_height + DUTY_CONFIRMATIONS - 1,
                ticket_height + DUTY_CONFIRMATIONS - 1, material_height)
    # Both inputs must exist. Only the ticket has a consensus maturity delay.
    earliest = max(duty_height, ticket_height + COINBASE_MATURITY)
    slots = response_blocks(start, earliest)
    if slots < MINIMUM_RESPONSE_BLOCKS:
        verdict = "insufficient_response_window"
    elif view_height < earliest:
        verdict = "ticket_immature"
    else:
        verdict = "eligible_in_model"
    return {"verdict": verdict, "start": start, "earliest_default": earliest, "usable_response_blocks": slots}


def verify_model():
    scenarios = (
        ("initial_last_immature", (1199, FUND_HEIGHT, FIRST_HEIGHT, FIRST_HEIGHT), "ticket_immature", 98),
        ("initial_at_maturity", (1200, FUND_HEIGHT, FIRST_HEIGHT, FIRST_HEIGHT), "eligible_in_model", 98),
        ("reorg_removes_ticket", (1200, FUND_HEIGHT, None, None), "active_input_absent", None),
        ("replacement_at_original_maturity", (1200, FUND_HEIGHT, REPLACEMENT_HEIGHT, REPLACEMENT_HEIGHT),
         "ticket_immature", 98),
        ("replacement_at_own_maturity", (1201, FUND_HEIGHT, REPLACEMENT_HEIGHT, REPLACEMENT_HEIGHT),
         "eligible_in_model", 98),
        ("reorg_removes_duty_but_keeps_ticket", (1200, None, FIRST_HEIGHT, FIRST_HEIGHT),
         "active_input_absent", None),
        ("duty_reappears_only_at_ticket_maturity", (1200, 1200, FIRST_HEIGHT, FIRST_HEIGHT),
         "insufficient_response_window", 0),
        ("late_material_at_five_block_boundary", (1200, FUND_HEIGHT, FIRST_HEIGHT, 1194), "eligible_in_model", 5),
        ("late_material_past_five_block_boundary", (1200, FUND_HEIGHT, FIRST_HEIGHT, 1195),
         "insufficient_response_window", 4),
        ("published_material_unavailable_to_responder", (1200, FUND_HEIGHT, FIRST_HEIGHT, None),
         "material_not_ready", None),
    )
    results = {}
    for name, inputs, expected, expected_slots in scenarios:
        result = assess(*inputs)
        require((result["verdict"], result.get("usable_response_blocks")) == (expected, expected_slots), (name, result))
        height, duty, ticket, material = inputs
        results[name] = {"height": height, "active_duty_height": duty, "active_ticket_height": ticket,
                         "material_ready_height": material, **result}
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    checks, transactions, fixture = verify_scripts()
    report = {
        "issue": 418, "fourthgraph_version": PROJECT_VERSION, "candidate": "material-bearing-coinbase-v1",
        "forth_sha256": sha256(SOURCE.read_bytes()).hexdigest(),
        "fixture": fixture, "transactions_hex_by_txid": transactions, "chain_gang_replay": checks,
        "chain_event_model": verify_model(), "candidate_status": "CONDITIONAL_ONLY",
        "remaining_blocker": "The Default covenant cannot establish that the ordinary duty outpoint "
                             "was already active when the coinbase published its material.",
    }
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(checks)} chain-gang checks and {len(report['chain_event_model'])} chain-event scenarios matched.")
    print("CONDITIONAL_ONLY: exact active material publication, with a stable duty and bounded material retrieval.")


if __name__ == "__main__":
    main()
