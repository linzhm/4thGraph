"""Run the Namespace reference verifier with the native or WASM build."""

import argparse
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = {
    "native": ROOT / "target/debug/namespace-reference",
    "wasm": ROOT / "target/wasm32-wasip1/debug/namespace-reference.wasm",
}
BUILD_COMMANDS = {
    "native": "cargo build --locked",
    "wasm": "cargo build --locked --target wasm32-wasip1",
}


def backend_command(backend, binary=None):
    artifact = Path(binary or ARTIFACTS[backend]).resolve()
    if not artifact.is_file():
        raise ValueError(f"build artifact not found at {artifact}. Run {BUILD_COMMANDS[backend]}.")
    if backend == "wasm":
        return ["node", str(ROOT / "scripts/namespace-wasm.mjs"), str(artifact)]
    return [str(artifact)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", nargs="?", default="-", help="JSON file, or '-' for stdin")
    parser.add_argument("--backend", choices=ARTIFACTS, default="native")
    parser.add_argument("--binary", type=Path, help="path to a native executable or WASM module")
    args = parser.parse_args()

    try:
        command = backend_command(args.backend, args.binary)
    except ValueError as error:
        parser.error(str(error))

    try:
        if args.request == "-":
            return subprocess.run(command, check=False).returncode

        with Path(args.request).open("rb") as request:
            return subprocess.run(command, stdin=request, check=False).returncode
    except OSError as error:
        parser.exit(2, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
