"""Build the single-identity MessageBox adapter from a pinned offline client checkout."""

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import subprocess


CLIENT = "5591c74611d53a18e71b99a50ac0119e6de67c96"
BINARY = "yns-messagebox-adapter"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("client", type=Path)
    parser.add_argument("build_directory", type=Path)
    args = parser.parse_args()
    client = args.client.resolve(strict=True)
    head = subprocess.check_output(["git", "-C", str(client), "rev-parse", "HEAD"], text=True).strip()
    status = subprocess.check_output(["git", "-C", str(client), "status", "--porcelain"])
    if head != CLIENT or status:
        raise ValueError(f"{client} must be a clean checkout at {CLIENT}")

    build = args.build_directory.resolve()
    build.mkdir()
    manifest = build / "Cargo.toml"
    manifest.write_text(f"""[package]
name = "{BINARY}"
version = "0.1.0"
edition = "2021"
publish = false

[[bin]]
name = "{BINARY}"
path = {json.dumps(str(Path(__file__).with_name("main.rs").resolve()))}

[dependencies]
async-trait = "0.1"
base64 = "=0.22.1"
libc = "0.2"
message-box-client = {{ path = {json.dumps(str(client))}, features = ["experimental-auth"] }}
serde = {{ version = "1", features = ["derive"] }}
serde_json = "1"
tokio = {{ version = "1", features = ["macros", "rt-multi-thread", "sync", "time"] }}
""", encoding="utf-8")
    # Add only this application to the client's existing exact dependency graph.
    lock = (client / "Cargo.lock").read_text(encoding="utf-8")
    package = f"""
[[package]]
name = "{BINARY}"
version = "0.1.0"
dependencies = [
 "async-trait",
 "base64 0.22.1",
 "libc",
 "message-box-client",
 "serde",
 "serde_json",
 "tokio",
]
"""
    marker = '\n[[package]]\nname = "yoke"\n'
    if lock.count(marker) != 1:
        raise ValueError("unexpected pinned client lock format")
    (build / "Cargo.lock").write_text(lock.replace(marker, package + marker, 1), encoding="utf-8")
    target = build / "target"
    subprocess.run(["cargo", "build", "--offline", "--locked", "--manifest-path", str(manifest)],
                   env=os.environ | {"CARGO_TARGET_DIR": str(target)}, check=True)
    binary = target / "debug" / BINARY
    with binary.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    print(json.dumps({"binary": str(binary), "sha256": digest, "client_revision": CLIENT}))


if __name__ == "__main__":
    main()
