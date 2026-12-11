"""Bind an approved CR03 project package to the current Foundry SDK."""

from fourthgraph.workflow.project_contract import ProjectContract
from shared.token_foundry import Adapter, AdapterPin, Operation, Phase, PROJECT_ABI


TEMPLATE = "coloroot-cr03@0.1.4"


def load_template(manifest, approved: AdapterPin) -> tuple[ProjectContract, Adapter]:
    host = ProjectContract(manifest, approved.profile_sha256)
    package = host.package
    if (package["profile"] + "@" + package["template_version"] != TEMPLATE
            or package["paths"] or host.optional_exports != {"build_script_pubkey"}
            or package["abi"] != PROJECT_ABI):
        raise ValueError("expected the current-ABI Coloroot CR03 template-only package")
    loaded = AdapterPin("coloroot", host.digest, package["module"]["sha256"], project_abi=package["abi"])

    def build(request):
        script = host.build_script_pubkey(request["template"], request["params"])
        return {"status": "Built", "script_pubkey": script.hex()}

    def recognize(request):
        return host.recognize(request["parent"], request["vout"])

    return host, Adapter(approved, loaded, {
        (Operation.BUILD_LOCK, Phase.PREPARE): build,
        (Operation.RECOGNIZE, Phase.VALIDATE): recognize,
    })
