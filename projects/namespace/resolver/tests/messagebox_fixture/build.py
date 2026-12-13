"""Build the native local MessageBox fixture from two exact, cached checkouts."""

import argparse
import json
import os
from pathlib import Path
import subprocess


CLIENT = "5591c74611d53a18e71b99a50ac0119e6de67c96"
SERVER = "c43f8da0dd4c9b7082933cd0f7398bb95e092794"
FIXTURE = "yns-archive-messagebox-fixture"


def pinned_checkout(path, revision):
    path = path.resolve(strict=True)
    head = subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()
    status = subprocess.check_output(["git", "-C", str(path), "status", "--porcelain"])
    if head != revision or status:
        raise ValueError(f"{path} must be a clean checkout at {revision}")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("client", type=Path)
    parser.add_argument("server", type=Path)
    parser.add_argument("build_directory", type=Path)
    args = parser.parse_args()
    client = pinned_checkout(args.client, CLIENT)
    server = pinned_checkout(args.server, SERVER)
    build = args.build_directory.resolve()
    build.mkdir()
    source = json.dumps(str((Path(__file__).with_name("src") / "main.rs").resolve()))
    client_path = json.dumps(str(client))
    manifest = build / "Cargo.toml"
    manifest.write_text(f"""[package]
name = "{FIXTURE}"
version = "0.1.0"
edition = "2021"
publish = false

[[bin]]
name = "{FIXTURE}"
path = {source}

[dependencies]
message-box-client = {{ path = {client_path}, features = ["experimental-auth"] }}
base64 = "=0.22.1"
serde = {{ version = "1", features = ["derive"] }}
serde_json = "1"
tokio = {{ version = "1", features = ["macros", "rt-multi-thread", "time"] }}
""", encoding="utf-8")
    # The client lock already pins every dependency, including the SDK commit.
    lock = (client / "Cargo.lock").read_text(encoding="utf-8")
    package = f"""
[[package]]
name = "{FIXTURE}"
version = "0.1.0"
dependencies = [
 "base64 0.22.1",
 "message-box-client",
 "serde",
 "serde_json",
 "tokio",
]
"""
    marker = '\n[[package]]\nname = "yoke"\n'
    (build / "Cargo.lock").write_text(lock.replace(marker, package + marker, 1), encoding="utf-8")
    target = build / "target"
    command = ["cargo", "build", "--offline", "--locked"]
    env = os.environ | {"CARGO_TARGET_DIR": str(target)}
    subprocess.run([*command, "--manifest-path", str(server / "Cargo.toml"), "--bin", "message-box-server"],
                   env=env, check=True)
    subprocess.run([*command, "--manifest-path", str(manifest), "--bin", FIXTURE], env=env, check=True)
    print(json.dumps({
        "YNS_ARCHIVE_NOTICE_MESSAGEBOX_HARNESS": str(target / "debug" / FIXTURE),
        "YNS_ARCHIVE_NOTICE_MESSAGEBOX_SERVER": str(target / "debug" / "message-box-server"),
        "client_revision": CLIENT,
        "server_revision": SERVER,
    }))


if __name__ == "__main__":
    main()
