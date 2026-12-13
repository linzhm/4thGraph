"""Independently replay the two running-sum fixture inputs with pinned chain-gang."""

import argparse
import json
from pathlib import Path
from time import perf_counter

from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, validate_spend
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.verification.stark.cli import digest, measure_stack, script_verdict


STATEMENTS = {"ordinary": (3, 7, 52), "wrap": (1, 18446744069414584313, 7)}


def replay(directory, other_unlock, expected_public):
    report = json.loads((directory / "verify.json").read_text(encoding="utf-8"))
    lock = (directory / "lock.bin").read_bytes()
    unlock = (directory / "unlock.bin").read_bytes()
    if (report["air"], report["public"], report["lock_sha256"], report["unlock_sha256"]) != (
        "running-sum", list(map(str, expected_public)), digest(lock), digest(unlock)
    ) or not report["script_verified"]:
        raise ValueError(f"{directory.name} needs its verified running-sum fixture")

    parent = Transaction((Input(b"\x01" * 32, 0),), (Output(2, lock),))
    spend = Transaction((Input(parent.txid_wire(), 0, unlock),), (Output(1, b"\x51"),))
    parent_raw = parent.serialize()
    request = {
        "schema": REQUEST_SCHEMA,
        "parents": [parent_raw.hex()],
        "utxo_heights": [120],
        "spend_height": 121,
        "activation_height": 200,
    }
    start = perf_counter()
    local_ok = script_verdict(lock, unlock)
    local_ms = (perf_counter() - start) * 1000
    measured_ok, peaks = measure_stack(lock, unlock)
    if not (local_ok and measured_ok) or script_verdict(lock, other_unlock):
        raise ValueError(f"unexpected local Script verdict for {directory.name}")

    spend_raw = spend.serialize()
    start = perf_counter()
    valid = validate_spend({**request, "transaction_hex": spend_raw.hex()})
    independent_ms = (perf_counter() - start) * 1000
    swapped = validate_spend({**request, "transaction_hex": spend.with_script(0, other_unlock).serialize().hex()})
    if valid["status"] != "accepted":
        raise ValueError(f"chain-gang {valid['status']} on {directory.name}: {valid.get('diagnostic', '')}")
    if swapped["status"] != "rejected":
        raise ValueError(f"chain-gang {swapped['status']} on the swapped {directory.name} witness")
    return {
        **report,
        "parent_bytes": len(parent_raw),
        "spend_bytes": len(spend_raw),
        "local_stack_peaks": peaks,
        "local_script_ms": round(local_ms, 2),
        "chain_gang_ms": round(independent_ms, 2),
        "chain_gang": valid,
        "swapped_witness": swapped["status"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="workspace containing the ordinary and wrap builds")
    args = parser.parse_args()
    ordinary, wrap = (args.output / name for name in ("ordinary", "wrap"))
    results = {
        "ordinary": replay(ordinary, (wrap / "unlock.bin").read_bytes(), STATEMENTS["ordinary"]),
        "wrap": replay(wrap, (ordinary / "unlock.bin").read_bytes(), STATEMENTS["wrap"]),
    }
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
