"""Build SP1 alpha variants in parallel, then benchmark their identical fixture in isolation."""

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from hashlib import sha256
import json
from pathlib import Path
import platform
from statistics import median
from time import perf_counter_ns

from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import encode_num, number, push
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.compiler.formula.ir import GENESIS_NUM_BYTES
from fourthgraph.compiler.script.builder import ScriptBuilder, compact_fragment
from fourthgraph.verification.stark.cli import script_verdict

from measure_quotient import SAMPLES, measure_layout
from verify import FIXTURE, MODULUS, PASS_FLAGS, QUOTIENT, QUOTIENT_SOURCE, emit_quotient, quotient_packet, replay_quotient

BASELINE = PASS_FLAGS["shared-modulus"]
SCRIPT_POLICY_BYTES = 500_000


def pass_names(mask):
    return [name for name, flag in PASS_FLAGS.items() if mask & flag]


def fixture():
    profile = json.loads((FIXTURE / "profile.json").read_bytes())
    oracle = json.loads((QUOTIENT / "host-oracle.json").read_bytes())
    order = json.loads((QUOTIENT / "chip-order.json").read_bytes())
    receipt = (FIXTURE / "fibonacci.core").read_bytes()
    return profile, order, oracle, receipt


def numeric_bounds():
    p = MODULUS
    inverse = pow(1 << 32, -1, p)
    largest_sbox_input = 2 * (p - 1)
    power = largest_sbox_input ** 7
    external = 35 * power
    internal = inverse * max((p - 1) * power + 15 * (p - 1), power + (15 + 32768) * (p - 1))
    factored = max(inverse * (power + 15 * (p - 1)), (p - 1) * (power + 1))
    bounds = {
        "seventh_power": power,
        "external_mix": external,
        "internal_mix_without_factor_pass": internal,
        "internal_mix_with_factor_pass": factored,
    }
    widths = {name: len(encode_num(value)) for name, value in bounds.items()}
    if max(widths.values()) > GENESIS_NUM_BYTES:
        raise ValueError("deferred S-box and mixing exceed the existing Genesis ScriptNum bound")
    return {
        "field_modulus": p, "sbox_exponent": 7, "montgomery_inverse": inverse,
        "sbox_input_max": largest_sbox_input, "existing_genesis_scriptnum_bytes": GENESIS_NUM_BYTES,
        "integer_upper_bounds": {name: str(value) for name, value in bounds.items()},
        "signed_scriptnum_bytes": widths,
    }


def fixture_transactions(lock, witness):
    # Offline framing only. A nonexistent outpoint and zero-value outputs avoid funding.
    previous = Transaction((Input(bytes(32), 0),), (Output(0, lock),))
    spend = Transaction((Input(previous.txid_wire(), 0, witness),), (Output(0, number(1)),))
    return previous, spend


def transaction_sizes(lock, witness):
    previous, spend = fixture_transactions(lock, witness)
    previous_bytes = len(previous.serialize())
    spend_bytes = len(spend.serialize())
    return {"locking_transaction_bytes": previous_bytes, "spending_transaction_bytes": spend_bytes,
            "transaction_pair_bytes": previous_bytes + spend_bytes}


def write_report(path, report):
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def validate_candidate(mask, output):
    directory = output / f"{mask:02d}"
    directory.mkdir()
    identity = {"mask": mask, "passes": pass_names(mask)}
    try:
        profile, order, oracle, receipt = fixture()
        packet, args, _ = quotient_packet(profile, order, oracle, receipt)
        builder = ScriptBuilder(QUOTIENT_SOURCE.read_text(), source_path=QUOTIENT_SOURCE)
        alpha = oracle["quotient_transcript"]["alpha_coefficients"]
        witness = push(packet)
        script = emit_quotient(builder, args, mask)
        baseline = emit_quotient(builder, args, BASELINE)
        replay = replay_quotient(profile, order, oracle, receipt, passes=mask)
        if replay["script_sha256"] != sha256(script).hexdigest():
            raise ValueError("normal replay entry emitted a different alpha lock")
        layout, permutation = measure_layout(builder, script, witness, alpha, packet, mask)
        prefix_bytes = layout["statement_and_lookup_prefix_bytes"]
        if script[:prefix_bytes] != baseline[:prefix_bytes]:
            raise ValueError("the candidate changed the statement and lookup prefix")
        reference = builder.emit("sp1-core-permute-with-passes", b"", BASELINE)
        vectors = [[0] * 16, [MODULUS - 1] * 16, list(range(16)),
                   [MODULUS - 1 if i % 2 else i for i in range(16)]]
        for vector in vectors:
            state = [b"lower stack item", *map(encode_num, vector)]
            if evaluate(permutation, state) != evaluate(reference, state):
                raise ValueError("full permutation output differs from the accepted baseline")
        report = {
            **identity, "status": "verified_offline", **layout,
            "script_sha256": replay["script_sha256"], "witness_sha256": replay["witness_sha256"],
            **transaction_sizes(script, witness),
            "script_bytes_over_500_kb": len(script) - SCRIPT_POLICY_BYTES,
            "delta_vs_accepted_lock_bytes": len(script) - len(baseline),
            "full_permutation_differential_vectors": len(vectors), "verdicts": replay["verdicts"],
        }
        (directory / "script.bin").write_bytes(script)
        write_report(directory / "replay.json", replay)
    except (OSError, ValueError, KeyError, TypeError) as error:
        report = {**identity, "status": "failed", "error": str(error)}
    write_report(directory / "validation.json", report)
    return report


def timed_replays(reports, witness, output):
    # This process is the only matrix worker left. Warm all candidates before timing.
    scripts = [(output / f"{report['mask']:02d}" / "script.bin").read_bytes() for report in reports]
    if not all(script_verdict(script, witness) for script in scripts):
        raise ValueError("a validated candidate failed before timing")
    samples = [[] for _ in scripts]
    order = list(range(len(scripts)))
    for repeat in range(SAMPLES):
        shift = repeat * 5 % len(order)
        interleaved = order[shift:] + order[:shift]
        if repeat % 2:
            interleaved.reverse()
        for index in interleaved:
            start = perf_counter_ns()
            verdict = script_verdict(scripts[index], witness)
            duration = perf_counter_ns() - start
            if not verdict:
                raise ValueError("a validated candidate failed during timing")
            samples[index].append(round(duration / 1_000_000, 3))
    for report, runs in zip(reports, samples, strict=True):
        report["offline_replay_ms"] = {"samples": runs, "median": median(runs)}


def non_dominated(reports, *, include_timing=False):
    def costs(row):
        structural = (row["script_bytes"], row["serialized_witness_bytes"], row["transaction_pair_bytes"],
                      *row["peak_stack"].values())
        return (*structural, row["offline_replay_ms"]["median"]) if include_timing else structural

    def dominates(other, row):
        pairs = tuple(zip(costs(other), costs(row), strict=True))
        return all(a <= b for a, b in pairs) and any(a < b for a, b in pairs)

    return [row["mask"] for row in reports if not any(dominates(other, row) for other in reports)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="fresh local result directory")
    parser.add_argument("--jobs", type=int, default=3, choices=range(1, 5), help="parallel validation workers")
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    bounds = numeric_bounds()
    builder = ScriptBuilder(QUOTIENT_SOURCE.read_text(), source_path=QUOTIENT_SOURCE)
    baseline_block = builder.emit("sp1-absorb-block-with-passes", b"", BASELINE)
    stock_stack_saving = len(baseline_block) - len(compact_fragment(baseline_block))
    rows = []
    with ProcessPoolExecutor(max_workers=args.jobs) as executor:
        runs = [executor.submit(validate_candidate, mask, args.output) for mask in range(16)]
        for done in as_completed(runs):
            rows.append(done.result())
    rows.sort(key=lambda row: row["mask"])
    valid = [row for row in rows if row["status"] == "verified_offline"]
    if rows[BASELINE]["status"] != "verified_offline":
        raise ValueError("the accepted baseline did not verify")
    if rows[BASELINE]["script_sha256"] != json.loads((FIXTURE.parent / "v0.3.0" / "script-replay.json").read_bytes())["script_sha256"]:
        raise ValueError("the matrix baseline differs from c9325beb")
    profile, order, oracle, receipt = fixture()
    packet, _, receipt_digest = quotient_packet(profile, order, oracle, receipt)
    timed_replays(valid, push(packet), args.output)
    report = {
        "stage": "offline development evaluator through alpha",
        "baseline_commit": "c9325beb27525465e3a970182f6217adf2dd636d",
        "baseline_mask": BASELINE, "receipt_sha256": receipt_digest,
        "script_policy_reference_bytes": SCRIPT_POLICY_BYTES,
        "numeric_bounds": bounds,
        "stock_compaction_bytes_saved_per_baseline_absorb_block": stock_stack_saving,
        "validation_workers": args.jobs,
        "timing_environment": f"{platform.python_implementation()} {platform.python_version()} on {platform.system()} {platform.machine()}",
        "smallest_verified_mask": min(valid, key=lambda row: row["script_bytes"])["mask"],
        "structural_pareto_masks": non_dominated(valid),
        "observed_timing_pareto_masks": non_dominated(valid, include_timing=True),
        "candidates": rows,
    }
    write_report(args.output / "matrix.json", report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
