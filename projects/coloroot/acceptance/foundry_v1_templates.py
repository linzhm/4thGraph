"""Check native Charter and current Coloroot WASM templates through Foundry."""

import argparse
from dataclasses import asdict, replace
from hashlib import sha256
from inspect import getfile
import json
from pathlib import Path
from subprocess import check_output

from fourthgraph.bsv.transaction import Transaction
from fourthgraph.workflow.project_contract import ContractError, ProjectContract
from shared.token_foundry import Adapter, AdapterPin, Operation, Phase, PROJECT_ABI, TemplateResult, UnsupportedCapability

from projects.coloroot.acceptance.test_wasm_template import archived_transaction
from projects.coloroot.contract.build_foundry_v1 import HERE, PLATFORM_REVISION, require_platform
from projects.coloroot.contract.foundry_templates_v1 import TEMPLATE, load_template


OUTPOINT = "736afbef9544c1b534e0d62f9613407597d8f49841c0732b229be129ce91e3b6:0"
OUTPUT_SHA256 = "fd37c91af1df9fa2d4be9ab01d458ba24a2b74dfd4699244ca963d3eafc9591f"
CR03_CASE_SHA256 = "289a00fef2501aea59ec67f2072a55055fde0994cf2cf56499c7cb27fde8da82"
LEGACY_MANIFEST_SHA256 = "73dc323fa00b10cef5c07b99fcddab177193f71407063c6a0731c3894f3e4a67"
SOURCES = {
    "foundry": PLATFORM_REVISION,
    "charter": "7c5a07f1fd88e94d98b27e783152ace9198f42f6",
}
BUILD = Operation.BUILD_LOCK, Phase.PREPARE
RECOGNIZE = Operation.RECOGNIZE, Phase.VALIDATE


def _approved_case(raw, digest):
    if sha256(raw).hexdigest() != digest:
        raise ValueError("Coloroot case differs from the independently approved digest")
    data = json.loads(raw)
    transaction = bytes.fromhex(data["transaction_hex"])
    parent = Transaction.parse(transaction)
    if len(transaction) != 10_973 or f"{parent.txid()}:0" != OUTPOINT:
        raise ValueError("the case does not contain the approved CR03 issuance")
    output = parent.outputs[0]
    if output.value != 10_000 or sha256(output.serialize()).hexdigest() != OUTPUT_SHA256:
        raise ValueError("the case does not contain the approved CR03 TxOut")
    return parent, {
        BUILD: ({"template": TEMPLATE, "params": data["params"]},
                {"status": "Built", "script_pubkey": output.script.hex()}),
        RECOGNIZE: ({"parent": parent, "vout": 0}, data["recognize"]),
    }


def approved_case(path, digest):
    return _approved_case(path.read_bytes(), digest)


def approved_archived_case():
    """Recover the exact approved case from the committed public inputs."""
    holder = json.loads((HERE / "build-inputs.json").read_bytes())["holder"]
    case = {
        "transaction_hex": archived_transaction(OUTPOINT).hex(),
        "params": {"holder": holder},
        "recognize": {"status": "Match", "parameters": holder},
    }
    raw = (json.dumps(case, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    return _approved_case(raw, CR03_CASE_SHA256)


def expect_failure(status, function, *args):
    try:
        function(*args)
    except (ContractError, UnsupportedCapability) as error:
        if error.status == status:
            return
        raise
    raise ValueError(f"expected rejection: {status}")


def check(adapter, cases):
    if type(adapter) is not Adapter or set(adapter.capabilities) != {BUILD, RECOGNIZE}:
        raise ValueError("expected the current Foundry adapter with exactly the template operations")
    verdicts = {}
    for (operation, phase), (request, expected) in cases.items():
        result = adapter.dispatch(operation, phase, request)
        if (type(result) is not TemplateResult or result.pin != adapter.pin or result.operation != operation
                or result.status != expected["status"] or dict(result.original) != expected):
            raise ValueError(f"{adapter.pin.protocol} diverged from its approved {operation}/{phase} result")
        verdicts[f"{operation}/{phase}"] = "passed"
    for operation, phases in ((Operation.TRANSFER, (Phase.PREPARE, Phase.ASSEMBLE)),
                              (Operation.RECEIVE, (Phase.VALIDATE,))):
        for phase in phases:
            expect_failure("UnsupportedCapability", adapter.dispatch, operation, phase, {})
            verdicts[f"{operation}/{phase}"] = "unsupported"
    return {"pin": asdict(adapter.pin), "operations": verdicts}


def check_coloroot_fields(adapter, parent):
    output = parent.outputs[0]
    holder = output.script[105:138]

    def lock_for(key):
        return output.script[:105] + key + output.script[138:]

    def recognize(candidate, status):
        tx = replace(parent, outputs=(candidate, *parent.outputs[1:]))
        result = adapter.dispatch(*RECOGNIZE, {"parent": tx, "vout": 0})
        if type(result) is not TemplateResult or result.status != status:
            raise ValueError(f"expected Coloroot recognition status {status}")
        return result

    invalid_keys = {
        "holder_prefix": b"\x04" + holder[1:],
        "holder_x_range": bytes.fromhex("02fffffffffffffffffffffffffffffffffffffffffffffffffffffffefffffc2f"),
        "holder_non_curve": b"\x02" + bytes(32),
    }
    for key in invalid_keys.values():
        expect_failure("InvalidParameters", adapter.dispatch, *BUILD, {"template": TEMPLATE, "params": {"holder": key.hex()}})
        recognize(replace(output, script=lock_for(key)), "NoMatch")

    for value in (0, 10_001):
        recognize(replace(output, value=value), "NoMatch")

    inverse = bytes([holder[0] ^ 1]) + holder[1:]
    lock = lock_for(inverse)
    built = adapter.dispatch(*BUILD, {"template": TEMPLATE, "params": {"holder": inverse.hex()}})
    if type(built) is not TemplateResult or dict(built.original) != {"status": "Built", "script_pubkey": lock.hex()}:
        raise ValueError("expected the opposite parity to remain a valid holder")
    recognized = recognize(replace(output, value=1, script=lock), "Match")
    if dict(recognized.original) != {"status": "Match", "parameters": inverse.hex()}:
        raise ValueError("expected the opposite parity holder to round-trip at the lower amount bound")
    return [*invalid_keys, "holder_parity", "amount_bounds"]


def replay(args):
    from charter_two_slot_case import two_slot_template_probe

    if PROJECT_ABI != "4thgraph.project-contract":
        raise ValueError("this comparison requires the promoted Foundry SDK")
    foundry = Path(getfile(Adapter)).resolve().parents[1]
    if not Path(getfile(ProjectContract)).resolve().is_relative_to(foundry / "src"):
        raise ValueError("use the same checkout for Foundry and the project ABI host")
    require_platform(foundry)
    charter_source = Path(getfile(two_slot_template_probe)).parent
    charter_revision = check_output(["git", "rev-parse", "HEAD"], cwd=charter_source, text=True).strip()
    if charter_revision != SOURCES["charter"]:
        raise ValueError("expected the pinned Charter checkout")
    parent, cases = approved_case(args.coloroot_case, args.approved_case_sha256)
    pin = AdapterPin("coloroot", args.approved_manifest_sha256, args.approved_module_sha256)
    _, coloroot = load_template(args.coloroot_manifest, pin)
    charter, charter_cases, charter_evidence = two_slot_template_probe(args.charter_archive)
    report = {
        "abi": PROJECT_ABI,
        "sources": SOURCES,
        "charter": {**check(charter, charter_cases), **charter_evidence, "implementation": "native"},
        "coloroot": {**check(coloroot, cases), "implementation": "wasm", "outpoint": OUTPOINT,
                     "output_sha256": OUTPUT_SHA256, "case_sha256": args.approved_case_sha256},
        "shared_verified": ["build_lock/prepare", "recognize/validate"],
        "script_verification": "not_run", "provenance": "not_run", "inclusion": "not_run", "current_spend": "unknown",
    }

    expect_failure("UnapprovedManifest", load_template, args.coloroot_manifest, replace(pin, profile_sha256="00" * 32))
    expect_failure("MissingContext", coloroot.dispatch, *RECOGNIZE, {"parent": parent, "vout": len(parent.outputs)})
    output = parent.outputs[0]
    changed_output = replace(output, script=bytes([output.script[0] ^ 1]) + output.script[1:])
    changed = replace(parent, outputs=(changed_output, *parent.outputs[1:]))
    response = coloroot.dispatch(*RECOGNIZE, {"parent": changed, "vout": 0})
    if type(response) is not TemplateResult or response.status != "NoMatch":
        raise ValueError("the Coloroot adapter matched a changed immutable output byte")
    expect_failure("InvalidParameters", coloroot.dispatch, *BUILD, {"template": TEMPLATE, "params": {"holder": "02"}})
    report["controls"] = ["manifest_pin", "vout", "immutable_lock", "holder_width", *check_coloroot_fields(coloroot, parent)]
    if args.legacy_manifest is not None:
        expect_failure("UnsupportedABI", ProjectContract, args.legacy_manifest, LEGACY_MANIFEST_SHA256)
        report["controls"].append("historical_abi")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("charter_archive", "coloroot_manifest", "coloroot_case"):
        parser.add_argument("--" + option.replace("_", "-"), required=True, type=Path)
    for option in ("approved_case_sha256", "approved_manifest_sha256", "approved_module_sha256"):
        parser.add_argument("--" + option.replace("_", "-"), required=True)
    parser.add_argument("--legacy-manifest", type=Path)
    print(json.dumps(replay(parser.parse_args()), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
