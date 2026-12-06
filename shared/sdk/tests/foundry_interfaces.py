"""Compare approved protocol capabilities without executing any live spend."""

import json
from pathlib import Path

from shared.token_foundry import (
    Adapter, AdapterPin, CONTRACT_VERSION, Operation, Phase, TemplateResult, UnsupportedCapability,
)


COLOROOT_MANIFEST = "73dc323fa00b10cef5c07b99fcddab177193f71407063c6a0731c3894f3e4a67"
COLOROOT_ISSUANCE = "736afbef9544c1b534e0d62f9613407597d8f49841c0732b229be129ce91e3b6"
COLOROOT_HANDOFF = "https://github.com/linzhm/4thGraph/issues/247#issuecomment-7453354513"

BUILD = (Operation.BUILD_LOCK, Phase.PREPARE)
RECOGNIZE = (Operation.RECOGNIZE, Phase.VALIDATE)
PREPARE = (Operation.TRANSFER, Phase.PREPARE)
ASSEMBLE = (Operation.TRANSFER, Phase.ASSEMBLE)
CAPABILITIES = (BUILD, RECOGNIZE, PREPARE, ASSEMBLE)
REQUIRED_SHARED = (BUILD, RECOGNIZE)
CHARTER_PIN = AdapterPin(
    "spv-token",
    "3117d7086959de30f9de355f8d860ad446900b2045eddcf520969d30345f1426",
    "2a90dbbd519ba4058e4a1d7226e34771e10d777809b420fd0bc0fca3f14b9101",
)
CHARTER_VECTOR = "projects/spv-token/fixtures/foundry/spv_foundry_split.json"


def name(capability):
    return "/".join(capability)


def coloroot_template_probe(manifest, case_path):
    from fourthgraph.bsv.transaction import Transaction
    from fourthgraph.workflow.project_contract import ContractError, ProjectContract

    host = ProjectContract(manifest, approved_digest=COLOROOT_MANIFEST)
    # The locally approved manifest pins both the profile and the module bytes.
    pin = AdapterPin("coloroot", COLOROOT_MANIFEST, host.package["module"]["sha256"],
                     project_abi=host.package["abi"])

    def build(request):
        try:
            lock = host.build_lock(request["template"], request["params"])
        except ContractError as error:
            if error.status == "UnsupportedCapability":
                raise UnsupportedCapability(str(error)) from error
            return {"status": error.status, "detail": str(error)}
        return {"status": "Built", "lock": lock.hex()}

    def recognize(request):
        try:
            return host.recognize(request["parent"], request["vout"])
        except ContractError as error:
            return {"status": error.status, "detail": str(error)}

    handlers = {RECOGNIZE: recognize}
    if "build_lock" in host.optional_exports:
        handlers[BUILD] = build
    adapter = Adapter(pin, pin, handlers)
    if case_path is None:
        return adapter, {}

    case = json.loads(case_path.read_text(encoding="utf-8"))
    parent = Transaction.parse(bytes.fromhex(case["transaction_hex"]))
    if parent.txid() != COLOROOT_ISSUANCE or not parent.outputs or parent.outputs[0].value != 10000:
        raise ValueError("fixture must include the approved CR03 issuance output at vout 0")
    expected_recognition = case["recognize"]
    if not isinstance(expected_recognition, dict) or expected_recognition.get("status") != "Match":
        raise ValueError("fixture must include the expected CR03 recognition result")
    template = f"{host.package['profile']}@{host.package['template_version']}"
    return adapter, {
        BUILD: ({"template": template, "params": case["params"]},
                {"status": "Built", "lock": parent.outputs[0].script.hex()}),
        RECOGNIZE: ({"parent": parent, "vout": 0}, expected_recognition),
    }


def run_interfaces(adapter, cases, backend):
    outcomes = {}
    for capability in CAPABILITIES:
        if capability not in adapter.capabilities:
            outcome = {"status": "unsupported_capability"}
        elif capability not in cases:
            outcome = {"status": "supported_not_exercised"}
        else:
            request, expected = cases[capability]
            try:
                result = adapter.dispatch(*capability, request)
                if isinstance(result, TemplateResult):
                    result = dict(result.original)
            except UnsupportedCapability:
                outcome = {"status": "unsupported_capability"}
            except Exception as error:
                outcome = {"status": "infrastructure_error", "detail": f"{type(error).__name__}: {error}"}
            else:
                if isinstance(result, dict) and result.get("status") == "ModuleFailure":
                    outcome = {"status": "infrastructure_error", "result": result}
                else:
                    outcome = {"status": "passed" if result == expected else "adapter_failed", "result": result}
        outcomes[name(capability)] = outcome
    return {
        "status": "loaded", "backend": backend, "abi": adapter.pin.project_abi,
        "profile_sha256": adapter.pin.profile_sha256, "artifact_sha256": adapter.pin.artifact_sha256,
        "capabilities": outcomes,
    }


def unavailable_coloroot():
    return {
        "status": "adapter_not_provided", "backend": "wasm", "profile_sha256": COLOROOT_MANIFEST,
        "evidence": COLOROOT_HANDOFF,
        "capabilities": {
            name(capability): {
                "status": "supported_not_exercised" if capability in (BUILD, RECOGNIZE) else "unsupported_capability",
                "source": "published_handoff",
            }
            for capability in CAPABILITIES
        },
    }


def run_interface_fixture(fixture, charter_provider, *, charter_archive=None, coloroot_manifest=None, coloroot_case=None):
    if fixture["contract_version"] != CONTRACT_VERSION:
        raise ValueError("unsupported Foundry fixture version")
    if charter_archive is None:
        split = next((stage for stage in fixture["sequence"] if stage["id"] == "split"), None)
        if split is None:
            raise ValueError("interface fixture is missing the Charter split stage")
        adapter, request, _ = charter_provider(split)
        if adapter.pin != CHARTER_PIN:
            raise ValueError("Charter adapter does not match the approved native fixture")
        vector = Path(__file__).resolve().parents[3] / CHARTER_VECTOR
        expected = {"signing": json.loads(vector.read_text(encoding="utf-8"))["signing"]}
        charter = run_interfaces(adapter, {PREPARE: (request, expected)}, "native")
    else:
        try:
            from charter_two_slot import TWO_SLOT_PIN, two_slot_template_probe

            adapter, cases, evidence = two_slot_template_probe(charter_archive)
            if adapter.pin != TWO_SLOT_PIN:
                raise ValueError("Charter adapter does not match the approved Two-Slot profile")
            charter = {**run_interfaces(adapter, cases, "native"), "evidence": evidence}
        except FileNotFoundError:
            charter = {"status": "adapter_not_provided", "detail": "approved Charter archive files are missing"}
        except (ImportError, OSError, ValueError, KeyError, TypeError) as error:
            charter = {"status": "infrastructure_error", "detail": f"{type(error).__name__}: {error}"}

    coloroot = unavailable_coloroot()
    if coloroot_manifest is not None:
        try:
            adapter, cases = coloroot_template_probe(coloroot_manifest, coloroot_case)
            coloroot = run_interfaces(adapter, cases, "wasm")
        except (ImportError, OSError, ValueError, KeyError, TypeError) as error:
            coloroot = {"status": "infrastructure_error", "detail": f"{type(error).__name__}: {error}"}
    elif coloroot_case is not None:
        raise ValueError("a Coloroot fixture requires the approved CR03 manifest")

    intersection = [
        key for key, outcome in charter.get("capabilities", {}).items()
        if outcome["status"] == "passed"
        and coloroot.get("status") == "loaded"
        and coloroot["capabilities"][key]["status"] == "passed"
    ]
    required = [name(capability) for capability in REQUIRED_SHARED]
    return {
        "contract_version": CONTRACT_VERSION, "required_shared": required, "shared_verified": intersection,
        "script_verification": "not_run",
        "parity_passed": all(key in intersection for key in required),
        "adapters": {"charter": charter, "coloroot": coloroot},
    }
