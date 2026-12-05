"""Compare public testnet bytes and the opt-in compact BIP143 witness."""

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path

from ecdsa import NIST256p
from ecdsa.ellipticcurve import INFINITY

from compare import ARCHIVED, PEER, compiled
from compile_p2pk_r1 import compile_lock, validated_point
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import decode_num, push, script_operations
from payment import unlock
from replay_r1 import (CONTEXT_PIN, FIXTURE, FLAG, FUNDING_COIN, Input, Node, Output, Replay,
                       Transaction, Tx, UTXO, chain_metadata)
from signature import authorization
from test_payment import fixture_signature, signer

PEER_PUBLIC_KEY = bytes.fromhex(
    "04f4d667712d8825372cd616b0b1b1a818e5eeb3681dd45c5bdd59fed9f21d5a7deaf"
    "92f9d261edec732b1529c1504fdd05cb34cb9c5d25d956ff9f7ffa417bde9"
)
CONSTRUCTION = "signed-comb-3"


def signed_table(base):
    # The published lock contains two six-tooth tables, one for each fixed base.
    teeth = [base * (1 << (43 * index)) for index in range(6)]
    anchor = teeth[-1]
    offsets = [INFINITY]
    for tooth in teeth[:-1]:
        anchor += -tooth
        offsets += [offset + 2 * tooth for offset in offsets]
    return {(point.x(), point.y()) for point in (anchor + offset for offset in offsets)}


def peer_case(node, activation):
    funding, spend = (
        Transaction.parse(bytes.fromhex((ARCHIVED / "fixtures" / f"brendan-{role}.hex").read_text()))
        for role in ("funding", "spend")
    )
    lock = funding.outputs[0].script
    if (funding.txid(), spend.txid(), spend.inputs[0].outpoint()) != (
            PEER["funding_txid"], PEER["spend_txid"], funding.txid_wire() + bytes(4)):
        raise ValueError("public comparison transactions differ from the pinned outpoint")
    if len(spend.inputs) != 1 or len(spend.outputs) != 1 or spend.outputs[0].script != b"\x51":
        raise ValueError("expected one input paying a single OP_TRUE output")
    if lock[46:51] != bytes.fromhex("0441000000") or lock[29149:29152] != bytes.fromhex("01416b"):
        raise ValueError("expected the published preimage and native binding to embed 0x41")
    curve = NIST256p.curve
    numbers = [decode_num(op[1:]) % curve.p() if op[0] in (31, 32, 33) else None
               for op in script_operations(lock)]
    literals = {(x, y) for x, y in zip(numbers, numbers[1:])
                if x is not None and y is not None and curve.contains_point(x, y)}
    g_rows = signed_table(NIST256p.generator)
    q_rows = signed_table(validated_point(PEER_PUBLIC_KEY))
    if (len(g_rows), len(q_rows), len(literals)) != (32, 32, 64) or g_rows | q_rows != literals:
        raise ValueError("the public key must reproduce every table entry in the published lock")
    context = dict(spend_height=activation + 1, activation_height=activation,
                   utxo_heights=(activation + 1,))
    validate_at_heights(spend, (funding,), **context)
    if node.verdicts(spend, (funding,), **context, timeout_us=50_000) != [True]:
        raise ValueError("BSV Node rejected the pinned testnet spend")
    return {
        **PEER, "lock_bytes": len(lock), "spend_bytes": len(spend.serialize()),
        "sighash": "41",
        "funding_satoshis": funding.outputs[0].value, "output_satoshis": spend.outputs[0].value,
        "matched_generator_points": len(g_rows), "matched_public_key_points": len(q_rows),
    }


def replay_case(replay, bootstrap, slot, mode, build, key, amount, output_amount, output_script, locktime):
    parent = UTXO(bootstrap, slot)
    funding = Transaction((Input(parent.outpoint.txid, parent.outpoint.vout),), (Output(amount, build.script),))
    funding = FUNDING_COIN.unlock(funding, 0, bootstrap, FLAG, None)
    replay.record(funding, (parent,))
    previous = (UTXO(funding, 0),)
    unsigned = Transaction((Input(funding.txid_wire(), 0),), (Output(output_amount, output_script),),
                           locktime=locktime)
    payment = unlock(unsigned, 0, amount, mode, lambda digest: fixture_signature(key, digest),
                     (build.pattern,), compact_bip143=build.compact_bip143)
    witness = payment.inputs[0].script
    auth = authorization(Tx.parse(unsigned.serialize()), 0, amount, mode)
    rejected = {
        "changed_locktime": replace(payment, locktime=locktime + 1),
        "changed_output_amount": replace(payment, outputs=(Output(output_amount - 1, output_script),)),
    }
    if mode == 0x41 and locktime == 0:
        adapter = build.script[:-len(compiled(build.public_key, CONSTRUCTION).script)]
        items, alt = evaluate(witness)
        expanded, extra = evaluate(adapter, items)
        if len(items) != 1 or alt or extra or len(expanded) != 4 or expanded[0] != auth.preimage:
            raise ValueError("compact witness must reproduce the canonical BIP143 preimage")
        # A redundant amount byte would encode the same preimage with a different txid.
        payload, = items
        rejected["nonminimal_amount"] = payment.with_script(0, push(payload[:-96] + b"\x00" + payload[-96:]))
    for invalid in rejected.values():
        replay.record(invalid, previous, expected=False)
    receipt = replay.record(payment, previous)
    return {
        "sighash": f"{mode:02x}", "spent_satoshis": amount, "output_satoshis": output_amount,
        "output_lock_bytes": len(output_script), "unlock_bytes": len(witness),
        "spend_bytes": receipt["bytes"], "txid": receipt["txid"], "mined": receipt["bsv_node"]["mined"],
        "chain_gang": receipt["chain_gang"]["transaction"],
        "rejected_by_both_engines": list(rejected),
    }


def compare():
    engine = chain_metadata()
    if engine["commit"] != CONTEXT_PIN:
        raise ValueError("use the pinned Chronicle-aware chain-gang")
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
    if node.call("getblockcount", []) or node.call("getconnectioncount", []):
        raise ValueError("use fresh peerless regtest")
    activation = int(os.environ["SCRIPT_LAB_CHRONICLE_HEIGHT"])
    peer = peer_case(node, activation)
    ordinary = compile_lock(PEER_PUBLIC_KEY, CONSTRUCTION)
    compact = compile_lock(PEER_PUBLIC_KEY, CONSTRUCTION, compact_bip143=True)
    key, public_key, _ = signer(FIXTURE["test_owner_scalars"][0])
    build = compile_lock(public_key, CONSTRUCTION, compact_bip143=True)
    amount = FIXTURE["funding_satoshis_per_output"]
    payment = FIXTURE["payment_satoshis_per_output"]
    cases = {
        "matched-op-true": (0x41, peer["funding_satoshis"], peer["output_satoshis"], b"\x51", 0),
        "compact-turnover": (0x41, amount, payment, build.script, 0),
        "ordinary-bip143": (0x41, amount, payment, build.script, 1),
        "chronicle-otda-all": (0x61, amount, payment, build.script, 0),
    }
    replay = Replay(node, 1, "chronicle-v2", activation)
    bootstrap = replay.fund(len(cases))
    payments = {label: replay_case(replay, bootstrap, slot, mode, build, key, source, destination, script, locktime)
                for slot, (label, (mode, source, destination, script, locktime)) in enumerate(cases.items())}
    return {
        "public_testnet": peer,
        "same_public_key_builds": {"standard": ordinary.metadata(), "compact": compact.metadata()},
        "regtest_fixture_build": build.metadata(), "regtest_payments": payments,
        "engines": {"bsv_node_version": node.version, "chain_gang": engine},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check-release", action="store_true")
    args = parser.parse_args()
    report = compare()
    if args.check_release:
        archived = json.loads((ARCHIVED / "brendan-comparison.json").read_bytes())

        def stable(data):
            return {**data, "regtest_payments": {
                name: {key: value for key, value in row.items() if key != "txid"}
                for name, row in data["regtest_payments"].items()
            }}

        if stable(report) != stable(archived):
            raise ValueError("replayed comparison differs from the archive")
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
