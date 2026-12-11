"""Prove and check the Forth street traces natively and under WASI."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess

from wasmtime import Engine, ExitTrap, Linker, Module, Store, WasiConfig

from check_street_stark import STATE
from setup_race import check

NAMES = ("rebet", "side-pots", "segment-1", "segment-2")
PLAN = 36 + 456 + STATE.size
ACTS = 36 + 200


def word(packet, offset, value):
    return packet[:offset] + struct.pack("<Q", value) + packet[offset + 8:]


def native(binary, *args, error=None):
    run = subprocess.run([binary, *args], cwd=binary.parent, check=False, capture_output=True, text=True)
    if error is None:
        check(run.returncode == 0, (run.args, run.stdout, run.stderr))
        print("native", args[0], args[1].stem, run.stdout.strip().replace("\n", " "))
        return dict(field.split("=") for field in run.stdout.split())
    check(run.returncode != 0 and error in run.stderr, (run.args, run.returncode, run.stderr))
    print("native rejected", args[1].stem, run.stderr.strip())
    return run.stderr.strip()


def wasi(module_path, workspace, binary, fixtures):
    engine = Engine()
    module = Module.from_file(engine, module_path)
    linker = Linker(engine)
    linker.define_wasi()

    def call(command, statement, proof, *trace, error=None):
        config = WasiConfig()
        config.argv = ["poker-street-stark-exp", command, statement.name, proof.name, *(p.name for p in trace)]
        config.preopen_dir(str(workspace), ".")
        config.stdout_file = str(workspace / "proof-wasi.stdout")
        config.stderr_file = str(workspace / "proof-wasi.stderr")
        store = Store(engine)
        store.set_wasi(config)
        exit_code = 0
        try:
            linker.instantiate(store, module).exports(store)["_start"](store)
        except ExitTrap as exit_trap:
            exit_code = exit_trap.code
        stderr = (workspace / "proof-wasi.stderr").read_text().strip()
        if error is not None:
            check(exit_code != 0 and error in stderr, (command, statement, exit_code, stderr))
            print("WASI rejected", statement.stem, stderr)
        else:
            check(exit_code == 0, (command, statement, exit_code, stderr))
            stdout = (workspace / "proof-wasi.stdout").read_text().strip().replace("\n", " ")
            print("WASI", command, statement.stem, stdout)

    for statement, proof, trace in fixtures:
        wasm_proof = proof.with_suffix(".wasi-proof")
        call("prove", statement, wasm_proof, trace)
        call("verify", statement, proof)
        native(binary, "verify", statement, wasm_proof)
        check(wasm_proof.read_bytes() == proof.read_bytes(), (statement, "WASI proof differs"))
    negatives = [(name, name, "OodEvaluationMismatch") for name in ("early-close", "side-pot-amount")]
    negatives.append(("side-pot-transplanted-txid", "side-pots", "InvalidOpeningArgument"))
    for statement_name, proof_name, error in negatives:
        call("verify", workspace / f"{statement_name}.statement", workspace / f"{proof_name}.proof", error=error)
    return [name for name, _, _ in negatives]


def controls(binary, workspace):
    rebet = (workspace / "rebet.statement").read_bytes()
    rebet_trace = (workspace / "rebet.trace").read_bytes()
    side = (workspace / "side-pots.statement").read_bytes()
    side_trace = (workspace / "side-pots.trace").read_bytes()
    side_proof = workspace / "side-pots.proof"
    rebet_proof = workspace / "rebet.proof"
    # Simulate a publisher who can re-sign/reprove, including a forged closed
    # state after the ninth action, rather than testing a stale proof alone.
    penultimate = list(STATE.unpack_from(rebet_trace, 9 * STATE.size))
    penultimate[0], penultimate[3] = 6, 0
    false_end = STATE.pack(*penultimate)
    early = word(rebet, 36, 9)
    early = early[:ACTS + 9 * 16] + bytes(16) + early[ACTS + 10 * 16:]
    early = early[:PLAN - STATE.size] + false_end + early[PLAN:]
    early_trace = rebet_trace[:9 * STATE.size] + false_end * 8
    mutant_padding = word(rebet_trace, 12 * STATE.size + 8, 9999)
    adversarial = {
        "early-close": (early, early_trace),
        "wrong-actor": (word(rebet, ACTS, 4), rebet_trace),
        "under-minimum-re-raise": (word(rebet, ACTS + 2 * 16 + 8, 5900), rebet_trace),
        "padding-changes-state": (rebet, mutant_padding),
        "side-pot-amount": (word(side, PLAN + 184 + 24, 7501), side_trace),
        "side-pot-eligibility": (word(side, PLAN + 192 + 24, 47), side_trace),
        "wrong-uncalled-refund": (word(side, PLAN + 32 + 24 + 16, 1999), side_trace),
    }
    rejected = {}
    for name, (statement, states) in adversarial.items():
        bad_statement = workspace / (name + ".statement")
        bad_trace = workspace / (name + ".trace")
        bad_proof = workspace / (name + ".proof")
        bad_statement.write_bytes(statement)
        bad_trace.write_bytes(states)
        native(binary, "prove", bad_statement, bad_proof, bad_trace)
        rejected[name] = native(binary, "verify", bad_statement, bad_proof, error="OodEvaluationMismatch")
    for name, statement, proof, mismatch in (
        ("side-pot-transplanted-txid", bytes([side[0] ^ 1]) + side[1:], side_proof, "InvalidOpeningArgument"),
        ("side-pot-transplanted-vout", side[:32] + bytes([1]) + side[33:], side_proof, "InvalidOpeningArgument"),
        ("nonzero-action-padding", word(rebet, ACTS + 10 * 16 + 8, 1), rebet_proof, "nonzero action padding"),
    ):
        bad_statement = workspace / (name + ".statement")
        bad_statement.write_bytes(statement)
        rejected[name] = native(binary, "verify", bad_statement, proof, error=mismatch)
    raw = rebet_proof.read_bytes()
    check(raw[-1] == 5, "Postcard degree field changed")
    wrong_degree = workspace / "wrong-degree.proof"
    wrong_degree.write_bytes(raw[:-1] + bytes([4]))
    rejected["wrong-trace-degree"] = native(binary, "verify", workspace / "rebet.statement", wrong_degree,
                                            error="wrong trace degree")
    return rejected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("prover", type=Path)
    parser.add_argument("wasm_prover", type=Path)
    parser.add_argument("receipt", type=Path)
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    binary = args.prover.resolve()
    fixtures = [tuple(workspace / f"{name}.{suffix}" for suffix in ("statement", "proof", "trace")) for name in NAMES]
    positives = {}
    for statement, proof, trace in fixtures:
        metadata = native(binary, "prove", statement, proof, trace)
        native(binary, "verify", statement, proof)
        positives[statement.stem] = {
            **{key: int(value) for key, value in metadata.items() if not key.endswith("_ms")},
            "statement_sha256": sha256(statement.read_bytes()).hexdigest(),
            "trace_sha256": sha256(trace.read_bytes()).hexdigest(),
            "proof_sha256": sha256(proof.read_bytes()).hexdigest(),
        }
    rejects = controls(binary, workspace)
    rejected_by_wasi = wasi(args.wasm_prover.resolve(), workspace, binary, fixtures)
    report = {"profile": "babybear-postcard-street-stark-exp1", "positive_vectors": positives,
              "negative_vectors": rejects, "wasi_proofs_identical_to_native": True,
              "wasi_negative_vectors": rejected_by_wasi}
    args.receipt.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
