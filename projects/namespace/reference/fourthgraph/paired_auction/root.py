"""Exercise Root/Free fixtures with public test keys."""
import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys

REFERENCE = Path(__file__).resolve().parents[2]
REPOSITORY = Path(__file__).resolve().parents[5]
sys.path[:0] = [str(REFERENCE), str(REPOSITORY / "src")]
from namespace_project.root import compile_root
from namespace_project._fixture import _key, funding_witness

def replay():
    bidder, bidder_pub, bidder_hash = _key(42)
    _, _, payout = _key(43)
    program = compile_root(chain_id=sha256(b"YNS synthetic chain").digest(), payout_hash=payout)
    from fourthgraph.bsv.spend_validation import validate_spend

    pair = program.pair
    signer = lambda parent, candidate, index, digest: funding_witness(bidder, digest, 0x41, pair.script.push)
    tx = pair.tx
    root = tx.Transaction((tx.Input(b"\x31" * 32, 1),), (tx.Output(program.root_amount, program.root_lock),))
    funding = tx.Transaction((tx.Input(b"\x32" * 32, 1),), (tx.Output(13_000, pair.payments.p2pk_lock(bidder_pub)),))
    allocate = program.allocate(root)
    free = program.allocation_witness(allocate, root)
    state = program.first_state(free, bidder_hash, sha256(b"initial zone").digest(), 12_000)
    opening = program.opening(free, funding, state)
    cases = []

    def check(name, signed, parents, expected):
        raw = signed.serialize()
        receipt = validate_spend({
            "schema": "4thgraph.spend-request/1", "transaction_hex": raw.hex(),
            "parents": [parent.serialize().hex() for parent in parents],
            "utxo_heights": [3] * len(signed.inputs), "spend_height": 4, "activation_height": 2,
        })
        cases.append({"name": name, "expected": expected, "bytes": len(raw), "receipt": receipt,
                      "transaction_hex": raw.hex(), "matches": receipt["status"] == expected})

    check("root_creates_exact_free", free, (root,), "accepted")
    wrong_free = replace(allocate, outputs=(tx.Output(pair.credential_amount, b"\x51"),))
    check("wrong_free_lock", program.allocation_witness(wrong_free, root), (root,), "rejected")
    extra_root = replace(allocate, outputs=allocate.outputs + (tx.Output(1, b"\x51"),))
    check("extra_root_output", program.allocation_witness(extra_root, root), (root,), "rejected")
    check("free_creates_exact_pair", program.opening_witness(opening, free, funding, signer, state),
          (free, funding), "accepted")
    counterfeit_round = replace(state, round_id=sha256(b"copied round id").digest())
    bad_round = replace(opening, outputs=pair.pair_outputs(counterfeit_round))
    check("wrong_round", program.opening_witness(bad_round, free, funding, signer, counterfeit_round),
          (free, funding), "rejected")
    cheap = replace(state, price=program.minimum_price - 1)
    below_floor = replace(opening, outputs=pair.pair_outputs(cheap))
    check("below_opening_floor", program.opening_witness(below_floor, free, funding, signer, cheap),
          (free, funding), "rejected")
    check("swapped_pair_roles", program.opening_witness(replace(opening, outputs=opening.outputs[::-1]),
          free, funding, signer, state), (free, funding), "rejected")
    check("wrong_pair_code", program.opening_witness(opening, free, funding, signer, state, code=pair.code + b"\x61"),
          (free, funding), "rejected")
    return {"scope": "fixed-slot synthetic Root and OPEN Script replay", "root_lock_bytes": len(program.root_lock),
            "free_lock_bytes": len(program.free_lock), "cases": cases,
            "passed": all(case["matches"] for case in cases)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    report = replay()
    print(json.dumps(report, indent=2))
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
