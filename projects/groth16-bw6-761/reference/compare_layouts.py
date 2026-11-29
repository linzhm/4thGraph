"""Compare Miller layouts or final powers with matching proofs and transaction contexts."""

import argparse
import json
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from build import BASE_FINAL_POWER, BASE_LAYOUT, FINAL_POWERS, FUSED_LAYOUT, LAYOUTS, compile_template, digest
from replay import DEFAULT_FIXTURES, chain_check, check, make_transactions, mutate_coordinate, read_json
from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata, stack_profile
from fourthgraph.bsv.script import push


def compare(fixtures, samples, *, final_power=False):
    if final_power:
        plans = {power: {"layout": FUSED_LAYOUT, "final_power": power} for power in FINAL_POWERS}
    else:
        plans = {layout: {"layout": layout} for layout in LAYOUTS}
    names = tuple(plans)
    spec = read_json(fixtures / "public-9.json")
    packets = {key: bytes.fromhex(value) for key, value in read_json(fixtures / "proofs.json").items()}
    proof = packets["public-9"]
    packets["g1-order-two"] = mutate_coordinate(mutate_coordinate(proof, 0, 1), 1, 0)
    packets["g2-order-three"] = mutate_coordinate(mutate_coordinate(proof, 2, 0), 3, 2)
    unlocks = {key: push(packet) for key, packet in packets.items()}
    positive = ("public-9", "public-9-second")
    candidates, recorded, transactions = {}, {}, {}
    for name, options in plans.items():
        start = perf_counter_ns()
        lock, descriptor, _ = compile_template(spec, **options)
        build_ms = (perf_counter_ns() - start) / 1_000_000
        parent, spend = make_transactions(lock, unlocks["public-9"])
        variants = {}
        for proof_name, unlock in unlocks.items():
            accepted = chain_check(parent, spend.with_script(0, unlock)) is None
            check(f"{name} chain-gang {proof_name}", accepted, proof_name in positive)
            variants[proof_name] = accepted
        candidates[name] = {
            "template_id": descriptor["template_id"], "lock_sha256": digest(lock),
            "lock_bytes": len(lock), "unlock_bytes": len(unlocks["public-9"]),
            "transaction_total_bytes": len(parent.serialize()) + len(spend.serialize()),
            "build_ms": round(build_ms, 3), "chain_gang": variants,
        }
        recorded[name] = []
        transactions[name] = (lock, parent, spend)

    # Alternate traversal of the same candidates to reduce timing-order effects.
    for index in range(samples):
        for name in (names if index % 2 == 0 else reversed(names)):
            _, parent, spend = transactions[name]
            start = perf_counter_ns()
            error = chain_check(parent, spend)
            elapsed = (perf_counter_ns() - start) / 1_000_000
            check(f"{name} timed verdict", error, None)
            recorded[name].append(elapsed)

    for name, result in candidates.items():
        lock, _, _ = transactions[name]
        result["validation_median_ms"] = round(median(recorded[name]), 3)
        result["validation_sample_ms"] = [round(value, 3) for value in recorded[name]]
        result["stack"] = stack_profile(lock, unlocks["public-9"])

    return {
        "baseline": BASE_FINAL_POWER if final_power else BASE_LAYOUT,
        **({"arithmetic_layout": FUSED_LAYOUT} if final_power else {}),
        "chain_gang": chain_metadata(), "samples": samples,
        "fixture_sha256": {name: digest((fixtures / name).read_bytes()) for name in ("public-9.json", "proofs.json")},
        "selected_final_power" if final_power else "selected_layout": min(
            candidates, key=lambda name: candidates[name]["transaction_total_bytes"],
        ),
        "candidates": candidates,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    parser.add_argument("--final-power", action="store_true", help="hold the Miller layout fixed")
    parser.add_argument("--samples", type=int, default=7)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("--samples must be positive")
    if chain_metadata()["commit"] != CONTEXT_PIN:
        parser.error(f"chain-gang {CONTEXT_PIN} is required")
    result = json.dumps(compare(args.fixtures, args.samples, final_power=args.final_power), indent=2) + "\n"
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    else:
        print(result, end="")


if __name__ == "__main__":
    main()
