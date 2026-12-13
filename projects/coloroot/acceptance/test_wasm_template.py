"""Verify an approved CR03 WASM locking-template bundle against archived issuance."""

import argparse
from dataclasses import replace
from hashlib import sha256
import json
import lzma
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory


PROJECT = Path(__file__).resolve().parents[1]
ARCHIVE = PROJECT / "versions/v0.1.4"
ISSUED_SATS = 10_000
# Public holder from the archived first payment, used to exercise the variable slot.
ALTERNATE_HOLDER = "0354b960f6092fdb97ea5122cb140addee06d30b27c7e33b9fc855bd0e1f7c0926"


def archived_transaction(outpoint):
    txid, _ = outpoint.split(":")
    with lzma.open(ARCHIVE / "transactions.json.xz", "rt", encoding="utf-8") as source:
        return bytes.fromhex(json.load(source)[txid])


def recognize_wasm(host, parent, vout):
    from fourthgraph.bsv.transaction import Input

    output = parent.outputs[vout]
    outpoint = Input(parent.txid_wire(), vout).outpoint()
    return host.call("recognize", {"prevout": {
        "outpoint": outpoint.hex(), "amount": output.value, "lock": output.script.hex(),
    }})


def verify(manifest, approved, *, transaction=None):
    from fourthgraph.bsv.transaction import Input, Transaction, hash256
    from fourthgraph.workflow.project_contract import ContractError, ProjectContract, checked_file

    manifest = manifest.resolve()
    host = ProjectContract(manifest, approved)
    package = host.package
    if (package["profile"], package["template_version"]) != ("coloroot-cr03", "0.1.4"):
        raise ValueError("expected the Coloroot v0.1.4 CR03 bundle")
    if package["paths"] or host.optional_exports != {"build_lock"}:
        raise ValueError("expected the locking-template capability")
    template = f'{package["profile"]}@{package["template_version"]}'
    slot, = package["parameters"]
    fixture_path = checked_file(manifest.parent, package["fixtures"])
    fixture = json.loads(fixture_path.read_bytes())
    if fixture["fixture"] != "coloroot-cr03-issuance" or fixture["fixture"] != package["fixture"]:
        raise ValueError("expected the approved CR03 issuance fixture descriptor")
    if fixture["network"] != "regtest":
        raise ValueError("expected the archived regtest fixture")
    outpoint = fixture["outpoint"]
    raw = archived_transaction(outpoint) if transaction is None else transaction.read_bytes()
    _, index = outpoint.split(":")
    vout = int(index)
    if outpoint != f"{hash256(raw)[::-1].hex()}:{vout}":
        raise ValueError("transaction differs from the approved issuance fixture outpoint")
    parent = Transaction.parse(raw)
    if not 0 <= vout < len(parent.outputs):
        raise ValueError("approved fixture output is absent from the issuance transaction")
    output = parent.outputs[vout]
    holder = output.script[slot["offset"]:slot["offset"] + slot["length"]].hex()
    code_start = package["forth_inputs"]["script_code_offset"]
    if sha256(output.script[code_start:]).hexdigest() != package["forth_inputs"]["script_code_sha256"]:
        raise ValueError("scriptCode differs from the issued output")
    cases = {}

    def check(name, actual, expected):
        if actual != expected:
            raise ValueError(f"{name} differs from the expected result")
        cases[name] = "passed"

    check("holder_slot", (slot["name"], slot["length"]), ("holder", 33))
    check("issued_quantity", output.value, ISSUED_SATS)
    recognized = host.recognize(parent, vout)
    check("recognize_issued_lock", recognized, {"status": "Match", "parameters": holder})
    built = host.build_lock(template, {"holder": recognized["parameters"]})
    check("build_issued_lock", built, output.script)
    check("issued_txout_roundtrip", replace(output, script=built).serialize(), output.serialize())

    def with_lock(lock):
        outputs = list(parent.outputs)
        outputs[vout] = replace(output, script=lock)
        return replace(parent, outputs=tuple(outputs))

    alternate_lock = host.build_lock(template, {"holder": ALTERNATE_HOLDER})
    check("recognize_alternate_holder", recognize_wasm(host, with_lock(alternate_lock), vout),
          {"status": "Match", "parameters": ALTERNATE_HOLDER})
    for label, offset in (("wrong_identity", slot["offset"] - 1), ("wrong_code", code_start)):
        lock = bytearray(output.script)
        lock[offset] ^= 1
        check(label, recognize_wasm(host, with_lock(bytes(lock)), vout), {"status": "NoMatch"})
    check("wrong_holder_width", host.call("build_lock", {
        "template": template, "params": {"holder": holder[:-2]},
    })["status"], "InvalidParameters")
    check("wrong_template_id", host.call("build_lock", {
        "template": template + "-other", "params": {"holder": holder},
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
            "template": template, "issued_outpoint": outpoint, "issued_sats": output.value,
            "holder_slot": slot, "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, nargs="?")
    parser.add_argument("--approved-sha256")
    fixture = parser.add_mutually_exclusive_group()
    fixture.add_argument("--transaction", type=Path, help="read the exact issuance transaction as raw bytes")
    fixture.add_argument("--export-transaction", type=Path, help="export the archived issuance transaction to a new file")
    args = parser.parse_args()
    if args.export_transaction is not None:
        if args.manifest is not None or args.approved_sha256 is not None:
            parser.error("--export-transaction takes only the destination for the raw transaction")
        outpoint = json.loads((PROJECT / "contract/cases.json").read_bytes())["outpoint"]
        raw = archived_transaction(outpoint)
        with args.export_transaction.open("xb") as output:
            output.write(raw)
        return
    if args.manifest is None or args.approved_sha256 is None:
        parser.error("verification requires a manifest and --approved-sha256")
    print(json.dumps(verify(args.manifest, args.approved_sha256, transaction=args.transaction), indent=2))


if __name__ == "__main__":
    main()
