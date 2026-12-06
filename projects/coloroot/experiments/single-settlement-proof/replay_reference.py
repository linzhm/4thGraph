"""Run the single-carrier relation over deterministic, local transactions."""

import json

from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction
from reference import Profile, ReferenceHistory, colored_output, extract_output, transaction_fields


SPONSOR_LOCK = b"\x76\xa9\x14" + b"s" * 20 + b"\x88\xac"


def fixture():
    anchor = Transaction((Input(b"a" * 32, 0),), (Output(100, b"\x00\x6a"),))
    sponsor = Transaction((Input(b"b" * 32, 0),), (Output(5, SPONSOR_LOCK),) * 12)
    profile = Profile(Input(anchor.txid_wire(), 0).outpoint(), 100)
    return profile, anchor, sponsor


def replay():
    profile, anchor, sponsors = fixture()
    history = ReferenceHistory(profile, (anchor.serialize(), sponsors.serialize()))
    completed = {}
    rows = {}

    def mark(tx, vout=0):
        return Input(tx.txid_wire(), vout)

    def pay(name, inputs, outputs):
        candidate = Transaction(inputs, outputs)
        final, expected = history.prepare(candidate)
        approved = history.accept(final.serialize(), expected.batches)
        assert transaction_fields(candidate) == transaction_fields(final)
        assert candidate.txid_wire() != final.txid_wire()
        receipts = [extract_output(final.serialize(), Outpoint(final.txid_wire(), vout), profile)
                    for vout in approved.color_outputs]
        rows[name] = {"colored_inputs": len(approved.color_inputs), "output_indexes": approved.color_outputs,
                      "colored_outputs": len(receipts), "ordinary_funding_inputs": len(approved.sponsor_inputs),
                      "carrier": approved.carrier, "reference_frames": sum(bool(i.script) for i in final.inputs),
                      "batches": tuple(len(group) for group in approved.batches), "fee_satoshis": approved.fee_satoshis,
                      "receipts": receipts}
        completed[name] = final
        return final

    issue = pay("approved_issuance", (mark(anchor), mark(sponsors, 0)),
                (colored_output(profile, 100, b"i" * 20),))
    one = pay("one_to_one", (mark(issue), mark(sponsors, 1)), (colored_output(profile, 100, b"o" * 20),))
    split = pay("one_to_two", (mark(one), mark(sponsors, 2)),
                (colored_output(profile, 60, b"l" * 20), Output(2, SPONSOR_LOCK),
                 colored_output(profile, 40, b"r" * 20)))
    left = pay("left_successor", (mark(split, 0), mark(sponsors, 3)),
               (colored_output(profile, 60, b"L" * 20),))
    right = pay("right_successor", (mark(split, 2), mark(sponsors, 4)),
                (colored_output(profile, 40, b"R" * 20),))
    merged = pay("two_to_one", (mark(sponsors, 5), mark(left), mark(right)),
                 (colored_output(profile, 100, b"m" * 20),))
    inputs = (mark(merged), *(mark(sponsors, vout) for vout in range(6, 12)))
    seven = tuple(colored_output(profile, 14 if i < 6 else 16, bytes((i,)) * 20) for i in range(7))
    pay("seven_input_seven_output", inputs, seven)

    return profile, completed, rows


def main():
    _, _, rows = replay()
    print(json.dumps({"reference_state_machine": "passed", "real_recursive_snark": "not_run",
                      "regtest_script": "not_run", "cold_wallet_proof": "not_run",
                      "same_shape_cost": "not_measured", "transactions": rows}, indent=2))


if __name__ == "__main__":
    main()
