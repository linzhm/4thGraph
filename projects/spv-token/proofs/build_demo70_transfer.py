"""Build and independently receive a signed Demo-70 transfer with change."""

import argparse
from pathlib import Path
import shutil
import subprocess
import sys
from time import perf_counter

from build_demo70_statement import (
    ROOT, SOURCES, TOOLCHAIN, absolute_path, check, checksum, command, compile_circuit,
    configure_imports, require_toolchain, r1cs_dimensions, setup_test_key, verify_statement, write,
)

CIRCUIT = "demo70_transfer"
CIRCUIT_SOURCES = (f"projects/spv-token/circuits/{CIRCUIT}.circom", *SOURCES[1:])


def construct_from_receive(args, out, policy):
    from demo70_context import read
    from demo70_transfer_context import output_for, parse_transaction, prevouts, sign_from_received
    from demo70_transfer_receipt import authorize_native, handoff, make_receipt
    from fourthgraph.bsv.transaction import Outpoint
    from run import EVIDENCE_DRAFTS, load_evidence_draft, replay_demo_profile

    replay, wallet, inbox = (out / name for name in ("replay", "r1", "inbox"))
    for directory in (replay, wallet, inbox):
        directory.mkdir()
    replay_demo_profile(args.toolchain, replay, None, None, False)
    prior_request = inbox / "predecessor.request.json"
    shutil.copyfile(replay / "demo-merge.input.json", prior_request)
    merge, _ = authorize_native(args.toolchain, wallet, "receive-script", prior_request)
    r1 = Outpoint(merge.txid_wire(), 0)
    check(merge.outputs[0] == output_for(policy, "r1"), "expected the 40-unit R1 output")
    adapter = load_evidence_draft(args.detached_toolchain, "detached_receipt")
    predecessor_key = {"path": str(args.predecessor_vk), "sha256": args.predecessor_vk_sha256}
    packet = make_receipt(merge, r1, policy, args.predecessor_proof)
    prior = handoff(adapter, policy, "r1-receive", merge, r1, predecessor_key, packet)
    check(prior["proof_status"] == "verified", "R1's predecessor must independently verify with its local test VK")
    write(inbox / "predecessor.receipt.json", packet)
    receive_record = wallet / "received.json"
    write(receive_record, {"transaction_hex": merge.serialize().hex(), "outpoint": r1.text(), "handoff": prior})

    genesis = read(replay / "demo-genesis.input.json")
    fee_wire, = genesis["parents"]
    fee_source = parse_transaction(fee_wire)
    cases = {}
    for stage, change in (("transfer", True), ("transfer-no-change", False)):
        saved = read(receive_record)
        tx = sign_from_received(saved, fee_source, policy, change=change)
        request = read(replay / f"demo-{stage}.input.json")
        request.update(transaction_hex=tx.serialize().hex(),
                       parents=[saved["transaction_hex"], fee_wire] if change else [saved["transaction_hex"]])
        check(request == read(replay / f"demo-{stage}.input.json"), "reconstructed payment differs from the pinned fixture")
        path = inbox / "payment.request.json" if change else wallet / "no-change.request.json"
        write(path, request)
        authorize_native(args.toolchain, wallet, f"{stage}-script", path)
        check(prevouts(tx)[0] == r1, "the newly signed payment did not spend the restored received coin")
        cases[stage] = {"txid": tx.txid(), "token_input": r1.text(),
                        "inputs": [point.text() for point in prevouts(tx)],
                        "transaction_bytes": len(tx.serialize()), "native_authorization": "accepted"}

    return {
        "handoff_revision": EVIDENCE_DRAFTS["detached_receipt"][0],
        "r1_stored_receipt": "r1/received.json", "r1_predecessor_credential": prior,
        "cases": cases,
    }


def verify_at_recipient(args, out, inbox, local_path, label, *, missing_predecessor=False):
    from demo70_context import read

    destination = out / label
    result = subprocess.run([
        sys.executable, str(Path(__file__).resolve()), "receive",
        "--toolchain", str(args.toolchain), "--detached-toolchain", str(args.detached_toolchain),
        "--inbox", str(inbox), "--local-config", str(local_path), "--output", str(destination),
    ], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    expected = 2 if missing_predecessor else 0
    check(result.returncode == expected, f"{label} exited {result.returncode}: {result.stdout.strip()}")
    return read(destination / "receive-report.json")


def prove_transfer(args, out, policy, manifest):
    from demo70_context import public_signals, read
    from demo70_transfer_context import parse_transaction, prevouts, witness
    from demo70_transfer_receipt import make_receipt
    from fourthgraph.bsv.transaction import Outpoint

    r1cs = out / f"{CIRCUIT}.r1cs"
    wasm = out / f"{CIRCUIT}_js/{CIRCUIT}.wasm"
    calculator = wasm.parent / "generate_witness.js"
    zkey, vk, vk_pin, manifest["parameters"] = setup_test_key(args, out, r1cs, manifest["circuit"], "demo70-transfer")
    inbox = out / "inbox"
    tx = parse_transaction(read(inbox / "payment.request.json")["transaction_hex"])
    inputs, public = witness(tx, policy)
    witness_input, wtns = out / "transfer.witness.json", out / "transfer.wtns"
    proof, public_path = out / "transfer.proof.json", out / "transfer.public.json"
    write(witness_input, inputs)
    started = perf_counter()
    command("node", calculator, wasm, witness_input, wtns, cwd=out)
    witness_seconds = perf_counter() - started
    started = perf_counter()
    command(args.snarkjs, "groth16", "prove", zkey, wtns, proof, public_path, cwd=out)
    prover_seconds = perf_counter() - started
    check(read(public_path) == public, "transfer proof used different public inputs")
    r2 = Outpoint(tx.txid_wire(), 0)
    write(inbox / "transfer.receipt.json", make_receipt(tx, r2, policy, proof))

    # Test pinning is local to R2's process and independent of the delivered packet.
    configuration = out / "r2.local-test.json"
    write(configuration, {
        "expected_r2_outpoint": r2.text(), "expected_r1_prevout": prevouts(tx)[0].text(),
        "transfer_vk": {"path": str(vk), "sha256": vk_pin},
        "predecessor_vk": {"path": str(args.predecessor_vk), "sha256": args.predecessor_vk_sha256},
    })
    started = perf_counter()
    received = verify_at_recipient(args, out, inbox, configuration, "r2")
    verify_seconds = perf_counter() - started
    check(received["test_receive_gate"] == "accepted"
          and received["ordinary_transfer"]["public_inputs"] == public, "R2 verified a different statement")
    sibling = public_signals(policy["policy_sha256"], policy["domain"], tx, 1)
    check(not verify_statement(vk, vk_pin, sibling, proof), "change output accepted the R2 payment proof")

    missing = out / "inbox-without-predecessor-credential"
    shutil.copytree(inbox, missing, ignore=shutil.ignore_patterns("predecessor.receipt.json"))
    blocked = verify_at_recipient(args, out, missing, configuration, "r2-missing-predecessor", missing_predecessor=True)
    check(blocked["ordinary_transfer"]["proof_status"] == "verified"
          and blocked["predecessor_credential"]["reason"] == "missing_receipt"
          and blocked["test_receive_gate"] == "blocked", "ordinary proof must not stand in for a predecessor credential")

    manifest.update(
        r2_receive=received,
        proof_measurement={"proof_sha256": checksum(proof), "proof_bytes": proof.stat().st_size,
                           "witness_bytes": wtns.stat().st_size, "witness_seconds": witness_seconds,
                           "prover_seconds": prover_seconds, "recipient_process_seconds": verify_seconds},
        controls={"sibling_public_output": "proof_rejected",
                  "missing_predecessor": "ordinary_proof_verified_receive_blocked",
                  "no_token_change": "native_authorization_only"},
    )


def run(args):
    from demo70_transfer_context import transfer_policy, write_transfer_include

    out = args.output
    out.mkdir()
    require_toolchain(args.toolchain)
    policy = transfer_policy()
    include = out / CIRCUIT_SOURCES[0].replace(f"{CIRCUIT}.circom", f"{CIRCUIT}_policy.circom")
    include.parent.mkdir(parents=True)
    write_transfer_include(policy, include)
    compiler = compile_circuit(args.circom, out, CIRCUIT_SOURCES)
    r1cs = out / f"{CIRCUIT}.r1cs"
    wasm = out / f"{CIRCUIT}_js/{CIRCUIT}.wasm"
    dimensions = r1cs_dimensions(r1cs)
    check((dimensions["public_inputs"], dimensions["public_outputs"]) == (4, 0),
          "compiled transfer changed the Demo-70 public ABI")

    report = {
        "status": "compiled",
        "scope": "received_coin_offline_transfer",
        "application_revision": command("git", "rev-parse", "HEAD", cwd=ROOT).strip(),
        "toolchain_revision": TOOLCHAIN,
        "policy_sha256": policy["policy_sha256"], "profile_sha256": policy["profile_sha256"],
        "public_inputs": ["policy_hash_hi128", "policy_hash_lo128", "receipt_hash_hi128", "receipt_hash_lo128"],
        "witness_schema": {"payment": "complete signed transfer wire bytes in native input order"},
        "policy_include_sha256": checksum(include),
        "units": {"consumed": policy["units"][0], "payment": policy["units"][1], "change": policy["units"][2]},
        "circuit": {**dimensions, "curve": "bls12381", "compiler": compiler,
                    "r1cs_sha256": checksum(r1cs), "r1cs_bytes": r1cs.stat().st_size,
                    "wasm_sha256": checksum(wasm), "wasm_bytes": wasm.stat().st_size},
        "approved_script_verifier_package": "unavailable",
        "approved_parameters_and_vk": "unavailable",
        "recursive_predecessor_verification_and_renewal": "not_run",
    }
    report.update(construct_from_receive(args, out, policy))
    path = out / "transfer-report.json"
    write(path, report)
    if args.ptau:
        prove_transfer(args, out, policy, report)
        report["status"] = "ordinary_and_separate_predecessor_test_proofs_verified"
        write(path, report)
    return path


def receive_main(arguments):
    p = argparse.ArgumentParser(description="Cold verify a transfer with local test pins.")
    for field in ("toolchain", "detached-toolchain", "inbox", "local-config", "output"):
        p.add_argument(f"--{field}", type=absolute_path, required=True)
    args = p.parse_args(arguments)
    configure_imports(args.toolchain)
    from demo70_context import read
    from demo70_transfer_receipt import receive

    try:
        require_toolchain(args.toolchain)
        report = receive(args.toolchain, args.detached_toolchain, args.inbox, read(args.local_config), args.output)
        write(args.output / "receive-report.json", report)
    except (ImportError, ValueError, KeyError, OSError) as error:
        p.exit(1, f"R2 receive failed: {error}\n")
    return 0 if report["test_receive_gate"] == "accepted" else 2


def main():
    if sys.argv[1:2] == ["receive"]:
        return receive_main(sys.argv[2:])
    p = argparse.ArgumentParser(description=__doc__)
    for field in ("toolchain", "detached-toolchain", "circom", "predecessor-vk", "predecessor-proof", "output"):
        p.add_argument(f"--{field}", type=absolute_path, required=True)
    p.add_argument("--predecessor-vk-sha256", required=True)
    p.add_argument("--snarkjs", type=absolute_path)
    p.add_argument("--ptau", type=absolute_path)
    p.add_argument("--ptau-sha256")
    args = p.parse_args()
    if args.ptau and (not args.snarkjs or not args.ptau_sha256):
        p.error("--ptau requires --ptau-sha256 and --snarkjs")
    configure_imports(args.toolchain)
    try:
        print(run(args))
    except (ImportError, ValueError, KeyError, OSError) as error:
        p.exit(1, f"Demo-70 transfer failed: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
