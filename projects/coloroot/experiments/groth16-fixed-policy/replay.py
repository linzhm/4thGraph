"""Compare the approved Groth16 verifier with two test-only linked variants."""

import argparse
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter

from fourthgraph.benchmark.validation import Node, chain_verdict
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.pushtx import PUBLIC
from fourthgraph.bsv.script import asm, script_operations
from fourthgraph.bsv.transaction import Input, Output, Transaction, blob
from fourthgraph.replay.workflow import TestKeys

from managed_fresh_controls import Fixture, load_proof_build


def digest(raw):
    return sha256(raw).hexdigest()


def check(tx, parents, expected, node, *, samples=1):
    timings = {"chain_gang_ms": [], "node_rpc_ms": []}
    for _ in range(samples):
        start = perf_counter()
        if chain_verdict(tx, parents) != all(expected):
            raise ValueError(f"chain-gang differs from expected verdict for {tx.txid()}")
        timings["chain_gang_ms"].append(1_000 * (perf_counter() - start))
        if node is not None:
            start = perf_counter()
            if tuple(node.verdicts(tx, parents, timeout_us=1_000_000)) != expected:
                raise ValueError(f"Node differs from expected per-vin verdict for {tx.txid()}")
            timings["node_rpc_ms"].append(1_000 * (perf_counter() - start))
    return {"expected_inputs": expected, "chain_gang_accepted": all(expected),
            "node_inputs": expected if node is not None else None,
            "median_ms": {engine: median(values) for engine, values in timings.items() if values}}


def component_spend(lock, witness):
    # These deterministic parents are used for Script replay with test inputs.
    parent = Transaction((Input(bytes.fromhex("12" * 32), 0),), (Output(10_000, lock),))
    spend = Transaction((Input(parent.txid_wire(), 0, witness),), (Output(9_000, asm("OP_1")),))
    return spend, (parent,)


def development_stack(code):
    peak_items = peak_bytes = 0

    def observe(main, alternate):
        nonlocal peak_items, peak_bytes
        items = main + alternate
        peak_items = max(peak_items, len(items))
        peak_bytes = max(peak_bytes, sum(map(len, items)))

    stack, alternate = evaluate(code, observe_stack=observe)
    if stack != [b"\x01"] or alternate:
        raise ValueError("development evaluator did not leave the canonical success stack")
    return {"combined_peak_items": peak_items, "combined_peak_payload_bytes": peak_bytes}


def check_components(output, report, node, samples):
    for name, evidence in report.items():
        path = output / name
        arithmetic = (path / "arithmetic.script").read_bytes()
        witness = (path / "archived-witness.script").read_bytes()
        tx, parents = component_spend(arithmetic, witness)
        evidence["archived_proof"] = check(tx, parents, (True,), node, samples=samples)
        wrong = tx.with_script(0, witness[:-1] + bytes([witness[-1] ^ 1]))
        evidence["changed_dynamic_limb"] = check(wrong, parents, (False,), node)
        evidence["development_stack"] = development_stack(witness + arithmetic)
    wrong_lock = (output / "wrong-policy/arithmetic.script").read_bytes()
    approved_witness = (output / "fixed-policy/archived-witness.script").read_bytes()
    tx, parents = component_spend(wrong_lock, approved_witness)
    return check(tx, parents, (False,), node)


def fresh_payment(baseline, path, node, *, archived_witness):
    circuit = "colorroot_spend_view"
    for name in (f"{circuit}_js", f"{circuit}.TEST-ONLY.zkey", f"{circuit}.TEST-ONLY.vk.json"):
        (path / name).symlink_to((baseline.output / name).resolve(strict=True))
    lock = (path / "verifier.script").read_bytes()
    if not lock.endswith(asm("OP_CODESEPARATOR") + baseline.script_code):
        raise ValueError("shadow verifier changed the authorized scriptCode")
    build = replace(baseline, output=path, verifier_lock=lock, verifier_field_hash=sha256(blob(lock)).digest())
    fixture = Fixture(node, build)
    companion = fixture.companion("shadow-fixed-policy")
    token = fixture.funding("shadow-fixed-policy-token", fixture.coin(10_000, "alice"))
    label = "fresh-shadow-payment"
    tx = fixture.spend(label, (token,), ("alice",), (fixture.coin(10_000, "bob"),), companion)
    record = json.loads((path / "settlement.json").read_bytes())
    parents = tuple(Transaction.parse(bytes.fromhex(raw)) for raw in record["previous_transactions"])
    signature, preimage, _ = script_operations(tx.inputs[2].script)
    archived_proof, _ = script_operations(archived_witness)
    stale = tx.with_script(2, signature + preimage + archived_proof)
    return {"settlement": fixture.cases[label], "preparation": fixture.preparations["shadow-fixed-policy"],
            "proof": json.loads((path / "proofs" / label / "verification.json").read_bytes()),
            "different_view_proof": check(stale, parents, (True, True, False), node)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("setup", "proof-tools", "proof", "public-signals", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--approved-setup-sha256", required=True)
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--fresh-payment", action="store_true")
    parser.add_argument("--node", action="store_true")
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("--samples must be positive")
    if digest((args.setup / "build.json").read_bytes()) != args.approved_setup_sha256:
        raise ValueError("retained setup manifest differs from local approval")
    metadata = chain_metadata()
    if metadata["commit"] != CONTEXT_PIN:
        raise ValueError(f"expected pinned chain-gang {CONTEXT_PIN}")
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"]) if args.node else None
    if node is not None and node.call("getconnectioncount", []) != 0:
        raise ValueError("Script replay requires a peerless regtest node")
    args.output.mkdir()
    baseline = load_proof_build(args.setup, args.proof_tools, args.output / "approved")
    tools = baseline.tools
    vk = baseline.output / "colorroot_spend_view.TEST-ONLY.vk.json"
    verify = subprocess.run([str(tools.snarkjs), "groth16", "verify", str(vk), str(args.public_signals), str(args.proof)],
                            check=True, capture_output=True, text=True)
    if "OK!" not in verify.stdout:
        raise ValueError("snarkjs did not verify the archived proof under the approved VK")
    command = [sys.executable, str(Path(__file__).with_name("build_shadow.py")), "--spv", str(tools.spv_checkout),
               "--holder", TestKeys().public["settle"].hex(), "--binding-key", PUBLIC.hex()]
    for name in ("setup", "output", "proof", "public_signals"):
        command.extend(("--" + name.replace("_", "-"), str(getattr(args, name).resolve())))
    subprocess.run(command, cwd=tools.linker_checkout, check=True,
                   env={**os.environ, "PYTHONPATH": str(tools.linker_checkout / "src")})
    variants = json.loads((args.output / "build-comparison.json").read_bytes())
    report = {"scope": "test-only verifier comparison on synthetic complete inputs",
              "setup_sha256": args.approved_setup_sha256, "archived_proof_sha256": digest(args.proof.read_bytes()),
              "archived_proof_snarkjs_verified": True, "chain_gang": metadata,
              "node_version": node.version if node is not None else None, "samples": args.samples,
              "variants": variants, "wrong_fixed_policy": check_components(args.output, variants, node, args.samples)}
    if args.fresh_payment:
        path = (args.output / "fixed-policy-per-round").resolve()
        report["fresh_payment"] = fresh_payment(baseline, path, node,
                                                archived_witness=(path / "archived-witness.script").read_bytes())
    result = json.dumps(report, indent=2) + "\n"
    (args.output / "report.json").write_text(result)
    print(result, end="")


if __name__ == "__main__":
    main()
