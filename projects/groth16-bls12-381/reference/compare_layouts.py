"""Rebuild and independently replay pinned verifier layouts on the same fixture."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

from replay_plan import PROJECT, build
from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.differential import is_chain_gang_script_rejection
from fourthgraph.bsv.script import asm
from fourthgraph.bsv.transaction import Input, Output, Transaction, blob
from fourthgraph.replay.bls12381_verifier import SOURCES, fixture, witness_controls
from fourthgraph.verification.bls12381.verifier import public_packet

LAYOUTS = ("projective-cofactor", "affine-witness")


def require_same_fixture(plans):
    """Never claim a comparison when statement, key or transaction policy differs."""
    fields = ("fixture_sha256", "verification_key_sha256", "input_sources_sha256", "transaction_version",
              "source_sha256", "source_modules", "entry", "stack_schedule")
    for field in fields:
        if any(field not in plan or plan[field] != plans[0].get(field) for plan in plans):
            raise ValueError(f"incompatible comparison: {field}")


def run(era):
    engine = chain_metadata()
    if engine["commit"] != CONTEXT_PIN:
        raise ValueError("use the pinned Chronicle-aware chain-gang")
    plans = [json.loads((PROJECT / f"versions/v0.14.0/replay-plan-{layout}.json").read_bytes())
             for layout in LAYOUTS]
    require_same_fixture(plans)
    _, cases = fixture()
    packets = [public_packet(SOURCES, signals) for signals, _ in cases]
    rows = []
    for layout, plan in zip(LAYOUTS, plans, strict=True):
        if plan["witness_layout"] != layout:
            raise ValueError(f"replay plan does not describe {layout}")
        version = plan["transaction_version"]
        start = perf_counter()
        artifact, witnesses = build(plan, era)
        build_seconds = perf_counter() - start
        lock = bytes.fromhex(artifact["script_hex"])
        funding = Transaction((Input(bytes([42]) * 32, 0),), (Output(1000, lock),), version=version)
        rows_for_layout = []
        encoded = list(witnesses.values())
        for index, (name, witness) in enumerate(witnesses.items()):
            draft = Transaction((Input(funding.txid_wire(), 0, witness),),
                                (Output(500, asm("OP_1")),), version=version)
            def validate(tx):
                validate_at_heights(tx, (funding,), spend_height=1001 if era == "chronicle" else 101,
                                    activation_height=1000, utxo_heights=(1001 if era == "chronicle" else 3,))
            start = perf_counter()
            validate(draft)
            replay_ms = (perf_counter() - start) * 1000
            controls = witness_controls(encoded, packets, index, artifact["proof_packet_bytes"],
                                        layout=layout, line_packet_bytes=artifact.get("pairing_line_packet_bytes", 0))
            for control, raw in controls.items():
                try:
                    validate(draft.with_script(0, raw))
                except ValueError as error:
                    if not is_chain_gang_script_rejection(error):
                        raise
                else:
                    raise ValueError(f"{layout} {name}: {control} unexpectedly accepted")
            rows_for_layout.append({"fixture": name, "witness_bytes": len(witness),
                                    "witness_sha256": sha256(witness).hexdigest(),
                                    "lock_and_witness_fields_bytes": len(blob(lock)) + len(blob(witness)),
                                    "synthetic_spend_bytes": len(draft.serialize()),
                                    "valid_replay_ms_single": replay_ms, "valid": True,
                                    "controls_rejected": list(controls)})
        rows.append({"layout": layout, "lock_bytes": len(lock), "lock_sha256": sha256(lock).hexdigest(),
                     "build_seconds_single": build_seconds, "cases": rows_for_layout})
    return {"schema": "4thgraph.verifier-layout-comparison/1", "era": era,
            "transaction_version": plans[0]["transaction_version"],
            "engine": engine, "fixture_sha256": plans[0]["fixture_sha256"],
            "verification_key_sha256": plans[0]["verification_key_sha256"],
            "scope": "synthetic complete-input Script replay; no funding ancestry or on-chain admission",
            "candidates": rows}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--era", choices=("genesis", "chronicle"), default="chronicle")
    cli.add_argument("--output", required=True, type=Path)
    args = cli.parse_args()
    report = run(args.era)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(args.output)


if __name__ == "__main__":
    main()
