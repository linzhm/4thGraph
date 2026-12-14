"""Compare four test-only Script plans using retained four-input WASM witnesses."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import subprocess
from time import perf_counter

from fourthgraph.benchmark import verifier_fixture
from fourthgraph.bsv.engine import chain_metadata
from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import push
from fourthgraph.bsv.spend_validation import validate_spend
from fourthgraph.compiler.verifier_link import Groth16Link
from fourthgraph.workflow.project_contract import checked_file

from four_input_package import (
    AFFINE_BYTES, FIXTURE, PLAN, TEST_VK_SHA256, authorization, describe, open_approved_package, require, write,
)
from replay_shared_fixture import retained_witness

SHARED = "b2d4f734f199022bd4d0c6c9a5a90f245fc825f1"
CARGO = "tools/chain-gang/0.14.0/Cargo.lock"
CARGO_SHA = "b04ea9ffb711e8b3da9f3b403b986a1f9fa34ce3ac70189665fe6981eeaade83"
ENGINE = {"version": "0.14.0", "commit": "a984c80ccdf40d7c33a3323725d22dec6f1c261f"}
FP2 = {"fp2_selection": "callsite"}
RESIDUE = {"residue_association": "accumulator-frobenius-first"}
PLANS = {"baseline": {}, "fp2": FP2, "residue": RESIDUE, "both": FP2 | RESIDUE}


def check_environment():
    root = Path(verifier_fixture.__file__).resolve().parents[3]
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    require(head == SHARED, "use the pinned #452 comparison checkout")
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "src", CARGO], cwd=root, check=True)
    require(describe(root / CARGO)["sha256"] == CARGO_SHA and chain_metadata() == ENGINE,
            "expected pinned Chain-gang 0.14.0 and Cargo.lock")


def witnesses(directory, receipt, linked, baseline):
    packets = []
    for name in ("case-1", "case-2"):
        proof = checked_file(directory, receipt["fresh_proofs"][name])
        case = {"proof": json.loads(proof.read_bytes()),
                "public": json.loads((FIXTURE / f"{name}.public.json").read_bytes())}
        packets.append(authorization(linked.verifier, linked.inputs, case))
    (a, _, first), (b, public, second) = packets
    crossed = push(a[:-AFFINE_BYTES] + b[-AFFINE_BYTES:]) + push(public)
    cases = {"case-1": first, "case-2": second, "crossed-statement": crossed}
    for name, unlock in cases.items():
        entry = receipt["cases"][name]["request"]
        require(retained_witness(directory, entry, baseline) == unlock, f"{name}: fresh witness differs")
    return cases


def peaks(lock, unlock, matched):
    # Include the prefix up to the failing VERIFY for the ordinary mismatch.
    main_peak = alt_peak = payload = 0

    def observe(main, alt):
        nonlocal main_peak, alt_peak, payload
        main_peak = max(main_peak, len(main))
        alt_peak = max(alt_peak, len(alt))
        payload = max(payload, sum(map(len, main)) + sum(map(len, alt)))

    stack, alt = evaluate(unlock, observe_stack=observe)
    require(not alt, "unexpected unlock altstack")
    try:
        stack, alt = evaluate(lock, stack, observe_stack=observe)
    except ScriptError as error:
        require(not matched and str(error).split()[0] == "VERIFY", f"unexpected evaluator failure {error}")
    else:
        require(matched and stack and any(stack[-1]) and not alt, "unexpected evaluator result")
    return {"main_items": main_peak, "alt_items": alt_peak, "combined_payload_bytes": payload}


def measure(parent, candidate, name, unlock, path):
    spend = candidate.with_script(0, unlock)
    request = verifier_fixture.replay_request(parent, spend)
    request["activation_height"] = request["utxo_heights"][0] - 1
    write(path, request)
    matched = name != "crossed-statement"
    samples = []
    for index in range(4):
        start = perf_counter()
        result = validate_spend(request, engine_commit=ENGINE["commit"])
        elapsed = (perf_counter() - start) * 1000
        require(result["status"] == ("accepted" if matched else "rejected")
                and result["engine"] == {"name": "chain-gang", **ENGINE}
                and result["txid"] == spend.txid(), f"{name}: unexpected replay {result}")
        if not matched:
            require(result["diagnostic"] == "Error evaluating the script `OP_VERIFY failed`",
                    "expected ordinary Script VERIFY rejection")
        if index:
            samples.append(round(elapsed, 3))
    return {"status": result["status"], "request_sha256": describe(path)["sha256"],
            "unlock_bytes": len(unlock), "spend_bytes": len(spend.serialize()),
            "validate_spend_ms": samples, "median_ms": median(samples),
            "stack_peak": peaks(parent.outputs[0].script, unlock, matched)}


def run(build, approved, fresh, output):
    check_environment()
    host, linked, baseline = open_approved_package(build, approved)
    receipt_path = fresh / "fresh-replay.json"
    receipt = json.loads(receipt_path.read_bytes())
    require(receipt["package_manifest_sha256"] == host.digest and receipt["exported_vk"]["sha256"] == TEST_VK_SHA256,
            "fresh package or VK differs")
    cases = witnesses(fresh, receipt, linked, baseline)
    source = build / "source"
    config = json.loads((source / "link.json").read_bytes())
    require(config["arithmetic_plan"] == PLAN, "unexpected baseline plan")
    for field in ("source", "verification_key"):
        config[field] = str(source / config[field])
    output.mkdir(parents=True)
    rows = {}
    for label, changes in PLANS.items():
        path = output / f"{label}.json"
        write(path, {**config, "arithmetic_plan": PLAN | changes})
        lock = Groth16Link(path).append(b"")
        if label == "baseline":
            require(lock == baseline, "recompiled baseline differs from WASM")
        parent, candidate = verifier_fixture.synthetic_spend(lock, max_unlock_bytes=max(map(len, cases.values())))
        results = {}
        for name, unlock in cases.items():
            row = measure(parent, candidate, name, unlock, output / f"{label}-{name}.spend.json")
            if label == "baseline":
                require(row["request_sha256"] == receipt["cases"][name]["request"]["sha256"],
                        "baseline spend request changed")
            results[name] = row
        rows[label] = {"overrides": changes, "lock_sha256": sha256(lock).hexdigest(), "lock_bytes": len(lock),
                       "parent_bytes": len(parent.serialize()), "cases": results}
        print(label, len(lock), flush=True)
    return {"engine": ENGINE, "shared_commit": SHARED, "cargo_lock_sha256": CARGO_SHA,
            "fresh_receipt_sha256": describe(receipt_path)["sha256"], "fresh_proofs": receipt["fresh_proofs"],
            "verification_key_sha256": TEST_VK_SHA256, "package_manifest_sha256": host.digest,
            "unlock_sha256": {k: sha256(v).hexdigest() for k, v in cases.items()},
            "timing": "in-process validate_spend wall ms, one warmup then three serial samples",
            "stack_source": "development evaluator through success or failing VERIFY",
            "baseline_plan": PLAN, "plans": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approved-sha256", required=True)
    for flag in ("build-dir", "fresh-dir", "output"):
        parser.add_argument("--" + flag, type=Path, required=True)
    args = parser.parse_args()
    report = run(args.build_dir.resolve(), args.approved_sha256, args.fresh_dir.resolve(), args.output.resolve())
    write(args.output / "passes.json", report)
