"""Third-party PELS Counter adapter using the public project-contract host."""

import argparse
import json
from pathlib import Path

from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.workflow.project_contract import ContractError, ProjectContract
from shared.token_foundry import Adapter, AdapterPin, Operation, Phase


PROFILE = "pels-counter"
PATH = "advance"
FEE = 1000


def load_counter(manifest, approved_digest):
    """Authenticate the package before binding the example's native spending path."""
    host = ProjectContract(manifest, approved_digest=approved_digest)
    module_digest = host.package["module"]["sha256"]
    approved = AdapterPin(PROFILE, approved_digest, module_digest)
    loaded = AdapterPin(host.package["profile"], host.digest, module_digest,
                        project_abi=host.package["abi"])

    def prepare(request):
        return host.prepare(request["parent"], request["candidate"], 0, PATH)

    def build_script_sig(request):
        # The protocol declares zero wallet authorizations for this path.
        wire = host.request(request["parent"], request["candidate"], 0, PATH)
        result = host.call("build_script_sig", {
            **wire, "prepared": request["prepared"], "authorizations": [],
        })
        if result["status"] != "Built":
            raise ContractError(result["status"], result.get("detail", "counter scriptSig construction rejected"))
        return result

    adapter = Adapter(approved, loaded, {
        (Operation.TRANSFER, Phase.PREPARE): prepare,
        (Operation.TRANSFER, Phase.ASSEMBLE): build_script_sig,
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--approved-sha256", required=True)
    args = parser.parse_args()
    host, adapter = load_counter(args.manifest, args.approved_sha256)
    parent = fixture_parent(host)
    recognized, candidate = advance_candidate(host, parent)
    request = {"parent": parent, "candidate": candidate}
    prepared = adapter.dispatch("transfer", "prepare", request)
    built = adapter.dispatch("transfer", "assemble", {**request, "prepared": prepared})
    print(json.dumps({
        "abi": adapter.pin.project_abi,
        "profile": adapter.pin.protocol,
        "recognize": recognized["status"],
        "prepare": "Prepared",
        "build_script_sig": built["status"],
        "candidate_sha256": prepared["candidate"],
        "sighash": prepared["mode"],
        "native_digest": prepared["digest"],
        "script_sig_bytes": len(bytes.fromhex(built["script_sig"])),
        "script_verification": "not_run",
    }, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
