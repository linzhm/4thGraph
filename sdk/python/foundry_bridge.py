"""Local Foundry application host for approved project-contract template packages."""

import argparse
import json
from pathlib import Path
from re import fullmatch

from fourthgraph.workflow.project_contract import ProjectContract
from shared.foundry_app import FoundryApplication, serve_stdio
from shared.token_foundry import Adapter, AdapterPin, Operation, Phase


def load_profile(root, entry):
    if not isinstance(entry, dict) or set(entry) != {
        "protocol", "manifest", "manifest_sha256", "artifact_sha256",
    }:
        raise ValueError("expected protocol, manifest and the two independently approved digests")
    if not all(isinstance(item, str) and item for item in entry.values()):
        raise ValueError("profile configuration fields must be nonempty strings")
    if not all(fullmatch(r"[0-9a-f]{64}", entry[key]) for key in ("manifest_sha256", "artifact_sha256")):
        raise ValueError("profile approval requires full lowercase SHA-256 digests")

    approved = AdapterPin(entry["protocol"], entry["manifest_sha256"], entry["artifact_sha256"])
    host = ProjectContract(root / entry["manifest"], approved.profile_sha256)
    loaded = AdapterPin(approved.protocol, host.digest, host.package["module"]["sha256"],
                        project_abi=host.package["abi"])

    def recognize(request):
        return host.recognize(request["parent"], request["vout"])

    def build_lock(request):
        script = host.build_script_pubkey(request["template"], request["params"])
        return {"status": "Built", "script_pubkey": script.hex()}

    handlers = {(Operation.RECOGNIZE, Phase.VALIDATE): recognize}
    if "build_script_pubkey" in host.optional_exports:
        handlers[Operation.BUILD_LOCK, Phase.PREPARE] = build_lock
    return Adapter(approved, loaded, handlers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="locally trusted profile configuration")
    config_path = parser.parse_args().config.resolve()
    try:
        config = json.loads(config_path.read_bytes())
        if not isinstance(config, dict) or not config or not all(config):
            raise ValueError("configuration must map profile names to approved packages")
        profiles = {name: load_profile(config_path.parent, entry) for name, entry in config.items()}
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    serve_stdio(FoundryApplication(profiles))


if __name__ == "__main__":
    main()
