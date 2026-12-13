"""Check the fixed SP1 slice with a second, independently SDK-verified Core receipt."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.bsv.script import push
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.verification.stark.cli import script_verdict

from measure_pass_matrix import BASELINE, fixture, transaction_sizes
from measure_quotient import measure_layout
from verify import QUOTIENT_SOURCE, emit_quotient, quotient_packet, replay, replay_quotient

INDEPENDENT_PUBLIC = "0b0000005900000090000000"
EVIDENCE = QUOTIENT_SOURCE.parents[1] / "versions/v0.4.0"


def check_candidate(mask, profile, order, oracle, receipt):
    packet, args, _ = quotient_packet(profile, order, oracle, receipt)
    builder = ScriptBuilder(QUOTIENT_SOURCE.read_text(), source_path=QUOTIENT_SOURCE)
    script = emit_quotient(builder, args, mask)
    witness = push(packet)
    alpha = oracle["quotient_transcript"]["alpha_coefficients"]
    verdict = replay_quotient(profile, order, oracle, receipt, passes=mask)
    if verdict["script_sha256"] != sha256(script).hexdigest() or verdict["witness_sha256"] != sha256(witness).hexdigest():
        raise ValueError("acceptance and the normal replay entry emitted different bytes")
    layout, _ = measure_layout(builder, script, witness, alpha, packet, mask)
    return {"mask": mask, "status": "passed", "script_bytes": len(script), "script_sha256": verdict["script_sha256"],
            "witness_bytes": len(witness), "witness_sha256": verdict["witness_sha256"],
            "alpha_coefficients": layout["alpha_coefficients"], "peak_stack": layout["peak_stack"],
            **transaction_sizes(script, witness), "verdicts": verdict["verdicts"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt", type=Path, required=True, help="independent native Core receipt")
    parser.add_argument("--oracle", type=Path, required=True, help="matching output of host.sh prove-acceptance")
    args = parser.parse_args()
    profile, order, archived_oracle, archived_receipt = fixture()
    matrix = json.loads((EVIDENCE / "pass-matrix.json").read_bytes())
    selected = matrix["smallest_verified_mask"]
    archived_packet, archived_args, archived_digest = quotient_packet(profile, order, archived_oracle, archived_receipt)
    if matrix["receipt_sha256"] != archived_digest or any(
        row["status"] != "verified_offline" for row in matrix["candidates"]
    ):
        raise ValueError("recorded original matrix does not cover the archived receipt")

    independent_receipt = args.receipt.read_bytes()
    independent_digest = sha256(independent_receipt).hexdigest()
    if independent_digest == archived_digest:
        raise ValueError("expected a different native Core receipt")
    oracle = json.loads(args.oracle.read_bytes())
    independent_profile = {**profile, "public_values_hex": INDEPENDENT_PUBLIC, "receipt_sha256": independent_digest}
    independent_packet, independent_args, _ = quotient_packet(independent_profile, order, oracle, independent_receipt)
    if independent_args[2] == archived_args[2] or independent_args[3] == archived_args[3]:
        raise ValueError("expected independent transcript coefficients")

    # The regular entry remains pinned. The test instantiates the same Forth words for n=11.
    try:
        quotient_packet(profile, order, oracle, independent_receipt)
    except ValueError as error:
        if str(error) != "fixture has a different public_values_hex":
            raise
    else:
        raise ValueError("the archived profile accepted a different public statement")
    prefix = replay(independent_profile, oracle, independent_receipt)
    with ProcessPoolExecutor(max_workers=3) as executor:
        runs = [executor.submit(check_candidate, row["mask"], independent_profile, order, oracle, independent_receipt)
                for row in matrix["candidates"]]
        candidates = []
        for row, run in zip(matrix["candidates"], runs, strict=True):
            try:
                candidates.append(run.result())
            except (OSError, ValueError, KeyError, TypeError) as error:
                candidates.append({"mask": row["mask"], "status": "failed", "error": str(error)})

    builder = ScriptBuilder(QUOTIENT_SOURCE.read_text(), source_path=QUOTIENT_SOURCE)
    checked = {}
    for mask in (BASELINE, selected):
        archived = emit_quotient(builder, archived_args, mask)
        independent = emit_quotient(builder, independent_args, mask)
        cases = {
            "original_lock_with_independent_witness": script_verdict(archived, push(independent_packet)),
            "independent_lock_with_original_witness": script_verdict(independent, push(archived_packet)),
        }
        if any(cases.values()):
            raise ValueError("a valid proof witness passed under a different public statement")
        checked[str(mask)] = cases

    scope = {
        "pinned_native_sdk_core_receipt_verification": "passed separately in the native SDK host commands on n=10 and n=11",
        "script_statement_lookup_and_alpha": "passed with exact per-statement inputs",
        "quotient_commitment_and_zeta": "unimplemented",
        "per_chip_air_and_quotient_opening_checks": "unimplemented",
        "authenticated_pcs_fri_and_merkle_openings": "unimplemented",
        "lookup_accumulator_and_global_memory_authentication": "unimplemented",
        "multi_shard_continuity": "unsupported by the single-shard profile",
        "complete_script_core_receipt_verification": "blocked on the preceding proof checks",
        "node_execution_and_policy": "unverified",
    }
    result = {
        "scope": scope,
        "original": {"receipt_sha256": archived_digest, "public_values_hex": profile["public_values_hex"],
                     "reused_matrix_masks": [row["mask"] for row in matrix["candidates"]]},
        "independent": {"receipt_sha256": independent_digest, "receipt_bytes": len(independent_receipt),
                        "public_values_hex": INDEPENDENT_PUBLIC, "captured_sdk_circuit": oracle["circuit_version"],
                        "sdk_verified_alpha_coefficients": oracle["quotient_transcript"]["alpha_coefficients"],
                        "prefix_replay": prefix, "quotient_replays": candidates},
        "archived_profile_rejects_independent_statement": True,
        "cross_statement_verdicts": checked,
    }
    print(json.dumps(result, indent=2))
    if any(row["status"] != "passed" for row in candidates):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
