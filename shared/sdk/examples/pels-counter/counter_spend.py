"""Third-party PELS Counter adapter using the public project-contract host."""

import argparse
from importlib.metadata import PackageNotFoundError
import json
from pathlib import Path

from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.workflow.project_contract import ContractError, ProjectContract
from shared.token_foundry import Adapter, AdapterPin, Operation, Phase


PROFILE = "pels-counter"
APPROVED_MANIFEST = "5b9f758728c5b520ed97297a2b167561eb1ba1014e33e980d93b8f387569b78b"
APPROVED_MODULE = "c58ee15c8f6a7e3a0a983a1eca7b5b4e42c0463c47bbdd83f770a49336409c05"
PATH = "advance"
FEE = 1000


def load_counter(manifest):
    """Authenticate the package before binding the example's native spending path."""
    host = ProjectContract(manifest, approved_digest=APPROVED_MANIFEST)
    approved = AdapterPin(PROFILE, APPROVED_MANIFEST, APPROVED_MODULE)
    loaded = AdapterPin(host.package["profile"], host.digest, host.package["module"]["sha256"],
                        project_abi=host.package["abi"])

    def prepare(request):
        return host.prepare(request["parent"], request["candidate"], 0, PATH)

    def assemble(request):
        # The protocol declares zero wallet authorizations for this path.
        wire = host.request(request["parent"], request["candidate"], 0, PATH)
        result = host.call("assemble_unlock", {
            **wire, "prepared": request["prepared"], "authorizations": [],
        })
        if result["status"] != "Assembled":
            raise ContractError(result["status"], result.get("detail", "counter assembly rejected"))
        return result

    adapter = Adapter(approved, loaded, {
        (Operation.TRANSFER, Phase.PREPARE): prepare,
        (Operation.TRANSFER, Phase.ASSEMBLE): assemble,
    })
    return host, adapter


def fixture_parent(host):
    """Provide an inert previous transaction with an output matching this package."""
    return Transaction((Input(bytes(32), 0),), (Output(3000, host.template),))


def advance_candidate(host, parent):
    """Construct the counter's immutably ordered, unsigned single-input candidate."""
    recognized = host.recognize(parent, 0)
    if recognized["status"] != "Match":
        raise ContractError(recognized["status"], recognized.get("detail", "counter recognition rejected"))
    previous = parent.outputs[0]
    state = int.from_bytes(bytes.fromhex(recognized["parameters"])[:4], "little")
    next_state = ((state + 1) & 0xffffffff).to_bytes(4, "little")
    successor = previous.script[:1] + next_state + previous.script[5:]
    candidate = Transaction((Input(parent.txid_wire(), 0),), (Output(previous.value - FEE, successor),))
    return recognized, candidate


def verify_script(parent, candidate, unlock):
    """Check the assembled single-input spend with the pinned production engine."""
    from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata

    try:
        engine = chain_metadata()
    except PackageNotFoundError as error:
        raise ValueError(f"Script verification requires chain-gang {CONTEXT_PIN}") from error
    if engine["commit"] != CONTEXT_PIN:
        raise ValueError(f"Script verification requires chain-gang {CONTEXT_PIN}")

    from tx_engine import Tx
    from fourthgraph.benchmark.validation import chain_verdict

    if not hasattr(Tx, "validate_with_chronicle_context"):
        raise ValueError("Script verification requires explicit-height validation")
    complete = candidate.with_script(0, bytes.fromhex(unlock))
    if not chain_verdict(complete, (parent,)):
        raise ContractError("ScriptRejected", "the production verifier rejected the assembled Counter transaction")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--verify-script", action="store_true", help="use the pinned production validator")
    args = parser.parse_args()
    host, adapter = load_counter(args.manifest)
    parent = fixture_parent(host)
    recognized, candidate = advance_candidate(host, parent)
    request = {"parent": parent, "candidate": candidate}
    prepared = adapter.dispatch("transfer", "prepare", request)
    assembled = adapter.dispatch("transfer", "assemble", {**request, "prepared": prepared})
    verification = "not_run"
    if args.verify_script:
        verify_script(parent, candidate, assembled["unlock"])
        verification = "verified"
    print(json.dumps({
        "abi": adapter.pin.project_abi,
        "profile": adapter.pin.protocol,
        "recognize": recognized["status"],
        "prepare": "Prepared",
        "assemble": assembled["status"],
        "candidate_sha256": prepared["candidate"],
        "sighash": prepared["mode"],
        "native_digest": prepared["digest"],
        "unlock_bytes": len(bytes.fromhex(assembled["unlock"])),
        "script_verification": verification,
    }, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
