"""Bind the current 4thGraph PELS Counter WASM package to Foundry."""

from fourthgraph.workflow.project_contract import ContractError, ProjectContract
from shared.token_foundry import Adapter, AdapterPin, Operation, Phase


def load_counter(manifest, approved: AdapterPin) -> tuple[ProjectContract, Adapter]:
    """Require an independently approved manifest and module before dispatch."""
    host = ProjectContract(manifest, approved.profile_sha256)
    loaded = AdapterPin(
        host.package["profile"], host.digest, host.package["module"]["sha256"],
        project_abi=host.package["abi"],
    )
    if loaded.protocol != "pels-counter":
        raise ValueError("expected the approved PELS Counter package")

    def prepare(request):
        return host.prepare(request["parent"], request["candidate"], 0, "advance")

    def assemble(request):
        if prepare(request) != request["prepared"]:
            raise ContractError("CandidateMismatch", "preparation does not match the candidate")
        script_sig = host.build_script_sig(request["parent"], request["candidate"], 0, "advance")
        return {"status": "Built", "script_sig": script_sig.hex()}

    return host, Adapter(approved, loaded, {
        (Operation.RECOGNIZE, Phase.VALIDATE):
            lambda request: host.recognize(request["parent"], request["vout"]),
        (Operation.TRANSFER, Phase.PREPARE): prepare,
        (Operation.TRANSFER, Phase.ASSEMBLE): assemble,
    })
