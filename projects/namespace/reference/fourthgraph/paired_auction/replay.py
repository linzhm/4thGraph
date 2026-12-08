"""Evaluate paired auction fixture transactions with public test keys."""
import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys

REFERENCE = Path(__file__).resolve().parents[2]
REPOSITORY = Path(__file__).resolve().parents[5]
sys.path[:0] = [str(REFERENCE), str(REPOSITORY / "src")]
from namespace_project.auction import PairState, compile_pair, SOURCE
from namespace_project._fixture import _key, sign_pair_fixture
SOURCE_ROOT = REPOSITORY / "src"

def replay():
    # These known fixture keys must never receive live funds.
    _, _, payout = _key(1)
    bidder_one, public_one, leader_one = _key(2)
    bidder_two, public_two, leader_two = _key(3)
    _, _, original = _key(4)
    template = compile_pair(payout_hash=payout)
    from fourthgraph.bsv.spend_validation import validate_spend

    tx = template.tx
    round_id = sha256(b"YNS synthetic paired auction fixture").digest()
    initial = PairState(round_id, original, sha256(b"initial zone").digest(), 100_001)
    state_one = PairState(round_id, leader_one, sha256(b"first bidder zone").digest(), 110_002)
    state_two = PairState(round_id, leader_two, sha256(b"second bidder zone").digest(), 121_003)
    anchor = tx.Transaction((tx.Input(b"\x10" * 32, 0),), template.pair_outputs(initial))
    funding_one = tx.Transaction(
        (tx.Input(b"\x20" * 32, 0),),
        (tx.Output(state_one.price + 10_000, template.payments.p2pk_lock(public_one)),),
    )
    funding_two = tx.Transaction(
        (tx.Input(b"\x30" * 32, 0),),
        (tx.Output(state_two.price + 10_000, template.payments.p2pk_lock(public_two)),),
    )
    results = []

    def run(name, candidate, parents, expected, *, height=112, next_state=None, funding=None, signer=None):
        signed, preimages = sign_pair_fixture(template, candidate, parents, next_state=next_state, funding=funding, signer=signer)
        actual_parents = parents if funding is None else (*parents, funding)
        raw = signed.serialize()
        request = {
            "schema": "4thgraph.spend-request/1",
            "transaction_hex": raw.hex(),
            "parents": list(dict.fromkeys(parent.serialize().hex() for parent in actual_parents)),
            "utxo_heights": [height - 1] * len(actual_parents),
            "spend_height": height,
            "activation_height": 2,
        }
        receipt = validate_spend(request)
        results.append({
            "case": name, "expected": expected, "status": receipt["status"], "receipt": receipt,
            "request": request, "txid": signed.txid(), "wire_bytes": len(raw),
            "covenant_preimage_bytes": [len(value) for value in preimages],
            "covenant_witness_bytes": [len(item.script) for item in signed.inputs[:len(parents)]],
        })
        return signed

    first = template.bid(anchor, funding_one, initial, state_one)
    first_signed = run(
        "first_exact_raise", first, (anchor, anchor), "accepted",
        height=105, next_state=state_one, funding=funding_one, signer=bidder_one,
    )
    second = template.bid(first_signed, funding_two, state_one, state_two)
    second_signed = run(
        "second_exact_raise", second, (first_signed, first_signed), "accepted",
        height=106, next_state=state_two, funding=funding_two, signer=bidder_two,
    )
    terminal = template.settlement(second_signed, state_two)
    pair = (second_signed, second_signed)
    run("settles_without_cooperating_signature", terminal, pair, "accepted")

    refund = replace(first.outputs[2], value=first.outputs[2].value - 1)
    run("incorrect_previous_refund", replace(first, outputs=first.outputs[:2] + (refund,)),
        (anchor, anchor), "rejected", height=105, next_state=state_one, funding=funding_one, signer=bidder_one)
    foreign = tx.Transaction((tx.Input(b"\x40" * 32, 0),), template.pair_outputs(state_two))
    mixed = replace(terminal, inputs=(terminal.inputs[0], replace(terminal.inputs[1], txid=foreign.txid_wire())))
    run("cross_parent_pair", mixed, (second_signed, foreign), "rejected")
    run("missing_auction_input", replace(terminal, inputs=terminal.inputs[:1]), pair[:1], "rejected")
    run("swapped_roles", replace(terminal, inputs=terminal.inputs[::-1]), pair, "rejected")

    lease, payout_output, marker = terminal.outputs
    for name, outputs in (
        ("wrong_winner", (replace(lease, script=template.payments.p2pkh_lock(leader_one)), payout_output, marker)),
        ("wrong_issuer_payout", (lease, replace(payout_output, value=state_two.price - 1), marker)),
        ("wrong_issuer_recipient", (lease, replace(payout_output, script=lease.script), marker)),
        ("wrong_lease_amount", (replace(lease, value=template.lease_amount - 1), payout_output, marker)),
        ("swapped_ordered_outputs", (payout_output, lease, marker)),
        ("wrong_zone", (lease, payout_output, replace(marker, script=marker.script[:40] + bytes(32) + marker.script[72:]))),
        ("wrong_expiry", (lease, payout_output, replace(marker, script=marker.script[:-4] + bytes(4)))),
        ("extra_output", terminal.outputs + (tx.Output(1, lease.script),)),
    ):
        run(name, replace(terminal, outputs=outputs), pair, "rejected")
    run("wrong_close_locktime", replace(terminal, locktime=template.close_height - 1), pair, "rejected")
    run("final_sequence", replace(terminal, inputs=tuple(replace(item, sequence=0xFFFFFFFF)
                                                          for item in terminal.inputs)), pair, "rejected")

    return {
        "schema": "yns.paired-auction-replay/1",
        "scope": "synthetic paired anchor; offline BID and settlement Script evaluation",
        "fourthgraph_source": str(SOURCE_ROOT),
        "paired_source_sha256": sha256(SOURCE.read_bytes()).hexdigest(),
        "settlement_source_sha256": sha256(SOURCE.with_name("settlement.fth").read_bytes()).hexdigest(),
        "code_sha256": sha256(template.code).hexdigest(),
        "code_bytes": len(template.code),
        "lock_bytes": len(anchor.outputs[0].script),
        "cases": results,
        "passed": all(item["status"] == item["expected"] for item in results),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        result = replay()
    except (ImportError, OSError, ValueError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")
    print(json.dumps(result, indent=2))
    return int(not result["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
