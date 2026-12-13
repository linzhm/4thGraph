"""Package the YNS Zone verification interface for a local Overlay client."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[2]
OPERATIONS = ("zone_root", "prove_zone_record", "verify_zone_record", "prove_leased_zone", "verify_leased_zone",
              "dns_zone_commitment", "prove_dns_zone", "verify_dns_zone", "wrap_update_btp", "unwrap_update_btp")


def build(destination):
    destination = destination.resolve()
    if destination.exists():
        raise ValueError("select a new package directory")
    cargo_target = ROOT / "target"
    subprocess.run(["cargo", "build", "--locked", "--release", "--lib", "--features", "app-reactor",
                    "--target", "wasm32-wasip1", "--target-dir", str(cargo_target)], cwd=ROOT, check=True)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="yns-zone-state-", dir=destination.parent) as directory:
        bundle = Path(directory) / "package"
        bundle.mkdir()
        module = bundle / "state.wasm"
        shutil.copyfile(cargo_target / "wasm32-wasip1/release/namespace_reference.wasm", module)
        manifest = {"schema": "yns.4thgraph-project/1", "components": {"state": {
            "abi": "yns.application/1", "entries": {operation: operation for operation in OPERATIONS},
            "module": {"file": module.name, "bytes": module.stat().st_size,
                       "sha256": sha256(module.read_bytes()).hexdigest()},
        }}}
        encoded = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()
        path = bundle / "manifest.json"
        path.write_bytes(encoded)
        digest = sha256(encoded).hexdigest()
        subprocess.run(["node", "--no-warnings", str(Path(__file__).with_name("call.mjs")), str(path), digest,
                        "--inspect"], check=True, stdout=subprocess.DEVNULL)
        bundle.rename(destination)
    return {"file": str(destination / "manifest.json"), "sha256": digest}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(build(args.output), sort_keys=True))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(2, f"YNS Zone package: {error}\n")


if __name__ == "__main__":
    main()
