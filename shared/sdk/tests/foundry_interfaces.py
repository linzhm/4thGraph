"""Compare approved protocol capabilities without executing any live spend."""

from hashlib import sha256
import json
from pathlib import Path
from re import fullmatch

from shared.token_foundry import (
    Adapter, AdapterPin, CONTRACT_VERSION, Operation, Phase, TemplateResult, UnsupportedCapability,
)
from shared.transaction import hash256


COLOROOT_MANIFEST = "73dc323fa00b10cef5c07b99fcddab177193f71407063c6a0731c3894f3e4a67"
COLOROOT_ISSUANCE = "736afbef9544c1b534e0d62f9613407597d8f49841c0732b229be129ce91e3b6"
COLOROOT_OUTPOINT = f"{COLOROOT_ISSUANCE}:0"
COLOROOT_ISSUANCE_BYTES = 10_973
COLOROOT_ISSUANCE_SATOSHIS = 10_000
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


def read_coloroot_case(case_path, approved_case_sha256):
    """Approve the exact case bytes before parsing any fixture-owned expectations."""
    if not isinstance(approved_case_sha256, str) or not fullmatch(r"[0-9a-fA-F]{64}", approved_case_sha256):
        raise ValueError("an independently approved CR03 case SHA-256 is required")
    raw_case = case_path.read_bytes()
    case_sha256 = sha256(raw_case).hexdigest()
    if case_sha256 != approved_case_sha256.lower():
        raise ValueError("CR03 case differs from its independently approved digest")
    case = json.loads(raw_case.decode("utf-8"))
    if not isinstance(case, dict) or not isinstance(case.get("transaction_hex"), str):
        raise ValueError("fixture must include the CR03 issuance transaction as hex")
    raw_tx = bytes.fromhex(case["transaction_hex"])
    if len(raw_tx) != COLOROOT_ISSUANCE_BYTES or hash256(raw_tx)[::-1].hex() != COLOROOT_ISSUANCE:
        raise ValueError(f"fixture must include the exact CR03 issuance for {COLOROOT_OUTPOINT}")
    params, recognition = case.get("params"), case.get("recognize")
    if not isinstance(params, dict) or any(not isinstance(value, str) for value in params.values()):
        raise ValueError("fixture must include the named CR03 template parameters as hex")
    if not isinstance(recognition, dict) or recognition.get("status") != "Match":
        raise ValueError("fixture must include the independent CR03 recognition result")
    return raw_tx, params, recognition, case_sha256


def coloroot_template_probe(manifest, case_path, approved_case_sha256, *, approved_manifest_sha256):
    manifest.stat()
    if case_path is not None:
        raw_tx, params, expected_recognition, case_sha256 = read_coloroot_case(case_path, approved_case_sha256)

    if not isinstance(approved_manifest_sha256, str) or not fullmatch(r"[0-9a-f]{64}", approved_manifest_sha256):
        raise ValueError("an independently approved CR03 package manifest SHA-256 is required")

    from fourthgraph.bsv.transaction import Transaction
    from fourthgraph.workflow.project_contract import ContractError, ProjectContract

    host = ProjectContract(manifest, approved_digest=approved_manifest_sha256)
    # The locally approved manifest pins both the profile and the module bytes.
    pin = AdapterPin("coloroot", host.digest, host.package["module"]["sha256"],
                     project_abi=host.package["abi"])

    def build(request):
        try:
            lock = host.build_script_pubkey(request["template"], request["params"])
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
    if "build_script_pubkey" in host.optional_exports:
        handlers[BUILD] = build
    adapter = Adapter(pin, pin, handlers)
    if case_path is None:
        return adapter, {}, {}

    parent = Transaction.parse(raw_tx)
    if not parent.outputs or parent.outputs[0].value != COLOROOT_ISSUANCE_SATOSHIS:
        raise ValueError(f"fixture must include the approved CR03 issuance output at {COLOROOT_OUTPOINT}")
    output = parent.outputs[0]
    template = f"{host.package['profile']}@{host.package['template_version']}"
    cases = {
        BUILD: ({"template": template, "params": params}, {"status": "Built", "lock": output.script.hex()}),
        RECOGNIZE: ({"parent": parent, "vout": 0}, expected_recognition),
    }
    evidence = {
        "outpoint": COLOROOT_OUTPOINT,
        "output_sha256": sha256(output.serialize()).hexdigest(),
        "case_sha256": case_sha256,
    }
    return adapter, cases, evidence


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


def run_interface_fixture(fixture, charter_provider, *, charter_archive=None, coloroot_manifest=None,
                          coloroot_manifest_sha256=None, coloroot_case=None, coloroot_case_sha256=None):
    if fixture["contract_version"] != CONTRACT_VERSION:
        raise ValueError("unsupported Foundry fixture version")
    if (coloroot_case is None) != (coloroot_case_sha256 is None):
        raise ValueError("the CR03 case and its independently approved SHA-256 must be supplied together")
    if coloroot_case is not None and coloroot_manifest is None:
        raise ValueError("a Coloroot fixture requires the approved CR03 manifest")
    if coloroot_manifest_sha256 is not None and coloroot_manifest is None:
        raise ValueError("a CR03 manifest digest requires a Coloroot package")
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
            adapter, cases, evidence = coloroot_template_probe(
                coloroot_manifest, coloroot_case, coloroot_case_sha256,
                approved_manifest_sha256=coloroot_manifest_sha256)
            coloroot = {**run_interfaces(adapter, cases, "wasm"), "handoff": COLOROOT_HANDOFF}
            if evidence:
                coloroot["evidence"] = evidence
        except (FileNotFoundError, PermissionError):
            coloroot["detail"] = "approved CR03 package or case files are unavailable"
        except (ImportError, OSError, ValueError, KeyError, TypeError) as error:
            coloroot = {"status": "infrastructure_error", "detail": f"{type(error).__name__}: {error}"}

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
