"""Measure pinned nChain BLS12-381 scripts for the neutral arity fixture on Genesis."""

import argparse
import json
import os
from pathlib import Path

from replay import PROJECT, digest, measured, replay

from fourthgraph.benchmark.validation import CONTEXT_PIN, Node, chain_metadata
from fourthgraph.bsv.script import push
from fourthgraph.replay.bls12381_verifier import witness_controls
from fourthgraph.verification.bls12381.build import ArithmeticPlan, ForthVerifier
from fourthgraph.verification.bls12381.verifier import (
    AFFINE_BYTES, FIELD_BYTES, fold_msm, public_packet, public_signals,
)

PROJECT381 = PROJECT.parent / "groth16-bls12-381"
BASELINE = PROJECT381 / "versions/v0.13.0/nchain-comparison.json"
FORTH_PLAN = PROJECT381 / "versions/v0.14.0/replay-plan-projective-cofactor.json"


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def replay_fourthgraph(fixture, node, samples, *, capture=None, offline_context=None):
    plan = json.loads(FORTH_PLAN.read_bytes())
    source = PROJECT381 / plan["source"]
    verifier = ForthVerifier(canonical_json(fixture["verification_key"]), source.read_bytes(), source_path=source,
                             witness_layout=plan["witness_layout"], script_era="genesis", entry=plan["entry"],
                             plan=ArithmeticPlan(**plan["script_eras"]["genesis"]["arithmetic_plan"]))
    sources = verifier.sources(None)
    lock, compile_ms = measured(verifier.compile, sources)
    artifact = verifier.artifact(sources, None, lock)
    cases = [fixture[name] for name in ("wrap", "other")]
    signals = [public_signals(json.dumps(case["public"])) for case in cases]
    public = [public_packet(sources, statement) for statement in signals]
    witnesses = [verifier.witness(statement, canonical_json(case["proof"]), sources=sources)
                 for statement, case in zip(signals, cases, strict=True)]
    rows = []
    for index, (case, witness) in enumerate(zip(cases, witnesses, strict=True)):
        crossed = witness_controls(witnesses, public, index, artifact["proof_packet_bytes"],
                                   layout=verifier.witness_layout)["crossed_statement_with_valid_msm"]
        controls = {"crossed_statement": crossed}
        if index == 0:
            prefix = witness[:-(len(push(public[0])) + AFFINE_BYTES)]
            for name, values in fixture.get("changed_statements", {}).items():
                changed = public_signals(json.dumps(values))
                claim = fold_msm(verifier.key, changed) or (0, 0)
                affine = b"".join(coord.to_bytes(FIELD_BYTES, "little") for coord in claim)
                controls[name] = prefix + affine + push(public_packet(sources, changed))
        result = replay(f"4thgraph-381-{index}", lock, witness, controls, node, samples,
                        capture=capture, offline_context=offline_context)
        rows.append({"public": case["public"], "proof_sha256": digest(canonical_json(case["proof"])), **result})
    return rows, {"compile_ms": compile_ms, "artifact_sha256": artifact["artifact_sha256"],
                  "witness_layout": verifier.witness_layout, "reference_plan_sha256": digest(FORTH_PLAN.read_bytes())}


def run(scripts, fixture_path, node, samples, *, compare_fourthgraph, capture=None):
    upstream = json.loads(scripts.read_bytes())
    reference = json.loads(BASELINE.read_bytes())
    fixture_bytes = fixture_path.read_bytes()
    fixture = json.loads(fixture_bytes)
    cases = [fixture[name] for name in ("wrap", "other")]
    public = [case["public"] for case in cases]
    if (upstream["revision"] != reference["nchain_revision"]
            or upstream["fixture_sha256"] != digest(fixture_bytes)
            or upstream["threshold"] != 6400):
        raise ValueError("nChain scripts do not match the pinned baseline and fixture")
    chain = chain_metadata()
    if chain["commit"] != CONTEXT_PIN:
        raise ValueError(f"replay requires chain-gang pinned to {CONTEXT_PIN}")

    activation = reference["activation_height"]
    if node and int(os.environ["SCRIPT_LAB_CHRONICLE_HEIGHT"]) != activation:
        raise ValueError("run with the original comparison's Genesis Script era")
    offline_context = {"spend_height": 4, "activation_height": activation, "utxo_heights": (3,)}

    replays = {}
    for name, layout in upstream["variants"].items():
        lock = bytes.fromhex(layout["lock"])
        replays[name] = []
        for index, (case, row) in enumerate(zip(cases, layout["statements"], strict=True)):
            controls = {"crossed_statement": bytes.fromhex(row["crossed"])}
            controls.update({label: bytes.fromhex(witness) for label, witness in row.get("controls", {}).items()})
            result = replay(f"nchain-{name}-{index}", lock, bytes.fromhex(row["witness"]),
                            controls, node, samples, capture=capture, offline_context=offline_context)
            replays[name].append({"public": case["public"], "proof_sha256": digest(canonical_json(case["proof"])), **result})

    fourthgraph = None
    if compare_fourthgraph:
        replays["4thgraph-projective-cofactor"], fourthgraph = replay_fourthgraph(
            fixture, node, samples, capture=capture, offline_context=offline_context,
        )
    if any(row["context"]["spend_height"] >= activation for rows in replays.values() for row in rows):
        raise ValueError("each comparison spend must run under Genesis")

    result = {
        "curve": "BLS12-381", "script_era": "genesis", "public_arity": len(public[0]),
        "nchain_revision": upstream["revision"], "modulo_threshold_bits": upstream["threshold"],
        "public_input_max_multipliers": upstream["public_input_max_multipliers"],
        "fixture_sha256": upstream["fixture_sha256"], "vk_sha256": digest(canonical_json(fixture["verification_key"])),
        "chain_gang": chain, "node_version": node.version if node else None, "samples": samples, "replays": replays,
    }
    if fourthgraph is not None:
        result["fourthgraph"] = fourthgraph
    if "changed_statements" in fixture:
        result["changed_statements"] = fixture["changed_statements"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scripts", type=Path, required=True, help="output of prepare_nchain_baseline.py")
    parser.add_argument("--fixture", type=Path, required=True, help="BLS12-381 fixture supplied to prepare_nchain_baseline.py")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=7)
    parser.add_argument("--compare-fourthgraph", action="store_true", help="also replay the same proof objects with 4thGraph BLS12-381")
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("--samples must be positive")
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
    if node.call("getblockcount", []) or node.call("getconnectioncount", []):
        raise ValueError("the replay requires fresh peerless regtest")
    result = run(args.scripts, args.fixture, node, args.samples, compare_fourthgraph=args.compare_fourthgraph)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(args.output)


if __name__ == "__main__":
    main()
