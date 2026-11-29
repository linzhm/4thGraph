"""Exercise an unpacked executable from outside the source checkout."""

import argparse
from dataclasses import replace
import json
from pathlib import Path
from shutil import copytree
import subprocess
import sys
from tempfile import TemporaryDirectory

from fourthgraph.benchmark.fixtures import FIXTURES
from fourthgraph.benchmark.spend_fixture import CONTEXT, linked_spends
from fourthgraph.bsv.engine import CONTEXT_PIN
from fourthgraph.bsv.script import asm
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.compiler.script.builder import ScriptBuilder


LINEAR_EXAMPLE = Path(__file__).resolve().parents[2] / "projects/workflow-examples/joint-linear"


def exercise(binary, directory):
    environment = {"PATH": str(directory / "no-system-python"), "HOME": str(directory),
                   "TMPDIR": str(directory), "LC_ALL": "C"}

    def run(command, args, document=None, *, status=0):
        result = subprocess.run([*command, *args], input=None if document is None else json.dumps(document),
                                env=environment, cwd=directory, text=True, capture_output=True, timeout=180)
        if result.returncode != status:
            raise ValueError(f"{args} exited {result.returncode}: {result.stdout} {result.stderr}")
        return json.loads(result.stdout)

    binary_command = [str(binary)]
    wheel_command = [sys.executable, "-m", "fourthgraph.cli"]
    (directory / "local.fth").write_text(": inc ( cell -- cell ) 1+ ;\n", encoding="utf-8")
    main = directory / "caller.fth"
    main.write_text("REQUIRE local.fth\n: increment ( cell -- cell ) inc ;\n", encoding="utf-8")
    if "increment" not in [entry["name"] for entry in run(binary_command, ["inspect", str(main)])["entries"]]:
        raise ValueError("bundled compiler could not inspect a local import")
    build = ["build", str(main), "--entry", "increment", "--optimize", "safe"]
    if run(binary_command, build) != run(wheel_command, build):
        raise ValueError("wheel and binary emit different word builds")
    curve = ["curve-multiply", "--curve", "secp256k1", "--operation", "joint", "--strategy", "auto"]
    if run(binary_command, curve) != run(wheel_command, curve):
        raise ValueError("wheel and binary emit different curve kernels")

    example = directory / "joint-linear"
    copytree(LINEAR_EXAMPLE, example)
    certificates = example / "certificates"
    expected = json.loads((certificates / "expected-models.json").read_text(encoding="utf-8"))["two"]
    verification = run(binary_command, ["cpn", "verify-linear-certificate", str(example / "two.json"),
                                        str(certificates / "unique-5-4.json"), "--expected-model-sha256", expected])
    proof = verification["completeness_check"]
    if (verification["status"] != "certificate_verified" or proof["classification"] != "unique"
            or proof["checker"]["backend"] != "wasmtime"):
        raise ValueError("bundled Wasmtime did not verify the fixed linear certificate")

    request = {"fixture": "square", "evaluation": "spend", "trace": True,
               "plans": [{}, {"passes": ["stack"]}]}
    report = run(wheel_command, ["experiment", "run", "-"], request)
    replay = run(binary_command, ["experiment", "replay", "-"], report)
    if report["run_id"] != replay["run_id"] or replay["frozen"]["spend"]["commit"] != CONTEXT_PIN:
        raise ValueError("bundled executable did not reproduce the wheel's spend experiment")
    pin_request = ["experiment", "pin", "-", "--candidate", replay["ranking"][0]]
    plan = run(binary_command, pin_request, replay)
    if run(binary_command, ["build", "--plan", "-"], plan) != run(wheel_command, ["build", "--plan", "-"], plan):
        raise ValueError("wheel and binary emit different fixed builds")

    fixture = FIXTURES["square"]
    script = ScriptBuilder(fixture.source(fixture.name).decode()).emit(fixture.entry, b"")
    _, parent, spend, rejected = next(linked_spends(fixture, script))
    check = {"schema": REQUEST_SCHEMA, "transaction_hex": spend.serialize().hex(),
             "parents": [parent.serialize().hex()], **CONTEXT}
    commands = ["validate-spend", "-"]
    receipt = run(binary_command, commands, check)
    if receipt["status"] != "accepted" or receipt["engine"]["commit"] != CONTEXT_PIN:
        raise ValueError("native engine verdict or provenance differs")
    if run(binary_command, commands, {**check, "transaction_hex": rejected.serialize().hex()}, status=3)["status"] != "rejected":
        raise ValueError("modified witness did not produce a script rejection")
    wrong = replace(parent, locktime=1)
    mismatch = {**check, "parents": [wrong.serialize().hex()]}
    if run(binary_command, commands, mismatch, status=2)["status"] != "request_error":
        raise ValueError("incorrect parent was classified as a script verdict")

    # An actual Chronicle-only opcode makes the attachment of the UTXO height observable.
    parent = replace(parent, outputs=(Output(10_000, asm("2 OP_2MUL 4 OP_NUMEQUAL")),), version=2)
    spend = Transaction((Input(parent.txid_wire(), 0),), (Output(9_000, asm("OP_1")),))
    check = {**check, "parents": [parent.serialize().hex()], "transaction_hex": spend.serialize().hex(),
             "activation_height": 2}
    run(binary_command, commands, check)
    run(binary_command, commands, {**check, "activation_height": 10}, status=3)
    return {"status": "passed", "engine": receipt["engine"], "experiment": replay["run_id"],
            "plan_sha256": plan["plan_sha256"], "linear_certificate_checker": proof["checker"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="4thgraph-binary-smoke-") as scratch:
        print(json.dumps(exercise(args.binary.resolve(), Path(scratch)), sort_keys=True))


if __name__ == "__main__":
    main()
