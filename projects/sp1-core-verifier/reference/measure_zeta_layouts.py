"""Compare equivalent Poseidon2 layouts on the two retained SDK-verified Core exports."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import encode_num, push
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.verification.stark.cli import script_verdict

from measure_pass_matrix import fixture, fixture_transactions, transaction_sizes
from verify import (
    ACCEPTANCE, INDEPENDENT_PUBLIC, MODULUS, ZETA, ZETA_SOURCE, emit_zeta,
    encode_zeta_export, measure_zeta,
)

TAIL_MASKS = tuple(15 | (index << 4) for index in range(8))
ZETA_MASKS = (*TAIL_MASKS, 255)
PROJECTION_MODEL = "linear full-rate blocks; excludes PCS verification and final sample/pad"
COMPACT_MASK = 255


def write_request(directory, lock_case, witness_case, lock, witness):
    parent, spend = fixture_transactions(lock, witness)
    request = {
        "schema": REQUEST_SCHEMA,
        "transaction_hex": spend.serialize().hex(),
        "parents": [parent.serialize().hex()],
        "utxo_heights": [120],
        "spend_height": 121,
        "activation_height": 200,
    }
    path = directory / f"{lock_case}-with-{witness_case}.json"
    path.write_text(json.dumps(request, indent=2) + "\n")


def measure(requests_dir=None, *, requests_only=False):
    profile, order, original, _ = fixture()
    independent = json.loads((ACCEPTANCE / "independent-host-oracle.json").read_bytes())
    exports = json.loads((ZETA / "host-zeta.json").read_bytes())
    cases = {
        "n10": encode_zeta_export(profile, order, original, exports["n10"]),
        "n11": encode_zeta_export(
            {**profile, "public_values_hex": INDEPENDENT_PUBLIC}, order, independent, exports["n11"],
        ),
    }
    builder = ScriptBuilder(ZETA_SOURCE.read_text(), source_path=ZETA_SOURCE)

    vectors = [[0] * 16, [MODULUS - 1] * 16, list(range(16)),
               [((i + 1) * 65537**2) % MODULUS for i in range(16)]]
    for raw in vectors if not requests_only else ():
        original_stack = [b"untouched", *map(encode_num, raw)]
        baseline = builder.emit("sp1-core-permute-with-passes", b"", 0)
        expected = evaluate(baseline, original_stack)
        for mask in ZETA_MASKS:
            alternate = builder.emit("sp1-core-permute-with-passes", b"", mask)
            if evaluate(alternate, original_stack) != expected:
                raise ValueError(f"Poseidon2 differs under mask {mask}")

    rows = {}
    for mask in (COMPACT_MASK,) if requests_only else ZETA_MASKS:
        case_results = {}
        for label, other in (("n10", "n11"), ("n11", "n10")):
            packet, args = cases[label]
            witness = push(packet)
            lock = emit_zeta(builder, args, mask)
            if requests_dir is not None and mask == COMPACT_MASK:
                write_request(requests_dir, label, label, lock, witness)
                write_request(requests_dir, label, other, lock, push(cases[other][0]))
            if requests_only:
                continue
            observed = measure_zeta(builder, lock, packet, args, mask)
            if script_verdict(lock, push(cases[other][0])):
                raise ValueError(f"mask {mask} {label} accepted the other statement")
            case_results[label] = {
                **observed,
                **transaction_sizes(lock, witness),
                "swapped_statement_rejected": True,
            }
        if requests_only:
            continue
        # Candidate estimates are not part of the replay; no full transcript is emitted.
        commitments = [exports[label]["zeta_transcript"]["opening_footprint"]["pcs_extension_evaluations"]
                       for label in cases]
        block_bytes = case_results["n10"]["quotient_absorb_bytes"]
        rows[str(mask)] = {
            "cases": case_results,
            "emitted_rate_block_sha256": sha256(
                builder.emit("sp1-absorb-block-with-passes", b"", mask),
            ).hexdigest(),
            "pcs_absorption_projection_bytes": {
                label: (fields * 4 // 8) * block_bytes
                for label, fields in zip(cases, commitments, strict=True)
            },
        }
    if requests_only:
        return None
    return {
        "scope": "pinned zeta offline replay; not a full proof verifier",
        "projection_model": PROJECTION_MODEL,
        "candidate_masks": list(ZETA_MASKS),
        "differential_full_permutation_vectors": len(vectors),
        "layouts": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-requests", type=Path, help="write four optimized offline spend requests only")
    args = parser.parse_args()
    if args.write_requests is None:
        print(json.dumps(measure(), indent=2))
    else:
        args.write_requests.mkdir(parents=True, exist_ok=False)
        measure(args.write_requests, requests_only=True)
