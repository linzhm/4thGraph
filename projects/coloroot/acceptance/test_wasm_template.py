"""Verify an approved CR03 WASM locking-template bundle against archived issuance."""

import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from fourthgraph.bsv.transaction import Input, Transaction
from fourthgraph.workflow.project_contract import ContractError, ProjectContract
from projects.coloroot.contract.build_script import issued_fixture
from projects.coloroot.protocol.token import SUPPLY


def recognize_wasm(host, parent, vout):
    output = parent.outputs[vout]
    outpoint = Input(parent.txid_wire(), vout).outpoint()
    return host.call("recognize", {"prevout": {
        "outpoint": outpoint.hex(), "amount": output.value, "lock": output.script.hex(),
    }})


def verify(manifest, approved):
    manifest = manifest.resolve()
    host = ProjectContract(manifest, approved)
    package = host.package
    if (package["profile"], package["template_version"]) != ("coloroot-cr03", "0.1.4"):
        raise ValueError("expected the Coloroot v0.1.4 CR03 bundle")
    if package["paths"] or host.optional_exports != {"build_lock"}:
        raise ValueError("expected the locking-template capability")
    template = f'{package["profile"]}@{package["template_version"]}'
    slot, = package["parameters"]
    parent, vout, value, holder, alternate = issued_fixture()
    output = parent.outputs[vout]
    code_start = package["forth_inputs"]["script_code_offset"]
    if sha256(output.script[code_start:]).hexdigest() != package["forth_inputs"]["script_code_sha256"]:
        raise ValueError("scriptCode differs from the issued output")
    cases = {}

    def check(name, actual, expected):
        if actual != expected:
            raise ValueError(f"{name} differs from the expected result")
        cases[name] = "passed"

    check("holder_slot", (slot["name"], slot["length"]), ("holder", 33))
    check("issued_quantity", (output.value, value), (SUPPLY, SUPPLY))
    recognized = host.recognize(parent, vout)
    check("recognize_issued_lock", recognized, {"status": "Match", "parameters": holder.hex()})
    built = host.build_lock(template, {"holder": recognized["parameters"]})
    check("build_issued_lock", built, output.script)
    check("issued_txout_roundtrip", replace(output, script=built).serialize(), output.serialize())

    def with_lock(lock):
        outputs = list(parent.outputs)
        outputs[vout] = replace(output, script=lock)
        return replace(parent, outputs=tuple(outputs))

    alternate_lock = host.build_lock(template, {"holder": alternate.hex()})
    check("recognize_alternate_holder", recognize_wasm(host, with_lock(alternate_lock), vout),
          {"status": "Match", "parameters": alternate.hex()})
    for label, offset in (("wrong_identity", slot["offset"] - 1), ("wrong_code", code_start)):
        lock = bytearray(output.script)
        lock[offset] ^= 1
        check(label, recognize_wasm(host, with_lock(bytes(lock)), vout), {"status": "NoMatch"})
    check("wrong_holder_width", host.call("build_lock", {
        "template": template, "params": {"holder": holder[:-1].hex()},
    })["status"], "InvalidParameters")
    check("wrong_template_id", host.call("build_lock", {
        "template": template + "-other", "params": {"holder": holder.hex()},
    })["status"], "UnknownTemplate")

    candidate = Transaction((Input(parent.txid_wire(), vout),), (output,))
    request = host.request(parent, candidate, 0, "transfer")
    for entry in ("prepare_spend", "assemble_unlock"):
        check(entry, host.call(entry, request)["status"], "UnsupportedPath")

    wrong_digest = ("1" if approved[0] == "0" else "0") + approved[1:]
    try:
        ProjectContract(manifest, wrong_digest)
    except ContractError as error:
        check("manifest_approval", error.status, "UnapprovedManifest")
    else:
        raise ValueError("host accepted an unapproved manifest")
    with TemporaryDirectory(prefix="coloroot-wasm-tamper-") as scratch:
        tampered = Path(scratch) / "package"
        shutil.copytree(manifest.parent, tampered)
        module = tampered / package["module"]["file"]
        module.write_bytes(module.read_bytes() + b"\x00")
        try:
            ProjectContract(tampered / manifest.name, approved)
        except ContractError as error:
            check("module_approval", error.status, "UnapprovedArtifact")
        else:
            raise ValueError("host accepted an unapproved module")

    return {"manifest_sha256": approved, "module_sha256": package["module"]["sha256"],
            "script_code_sha256": package["forth_inputs"]["script_code_sha256"],
            "template": template, "issued_outpoint": f"{parent.txid()}:{vout}", "issued_sats": value,
            "holder_slot": slot, "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--approved-sha256", required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.manifest, args.approved_sha256), indent=2))


if __name__ == "__main__":
    main()
