"""Rebuild the pinned standalone Charter executable without importing its legacy SDK."""

import argparse
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory


SOURCE_COMMIT = "7c5a07f1fd88e94d98b27e783152ace9198f42f6"
EXECUTABLE_SHA256 = "25424533d3e2b3e5cfdb868636f7e2e36579cfdcfc2bb161cd58b309eff82a40"
BUILD_PATHS = (
    "projects/spv-token/client",
    "projects/spv-token/reference",
    "projects/spv-token/recursion",
    "projects/spv-token/fixtures/two-slot-lifecycle-regtest",
    "projects/groth16/reference",
    "shared",
)


def build(source: Path, target: Path) -> str:
    if target.exists():
        raise FileExistsError(target)

    with TemporaryDirectory(prefix="4thgraph-charter-") as folder:
        scratch = Path(folder)
        snapshot = scratch / "source.tar"
        tree = scratch / "source"
        tree.mkdir()
        # Read only the pinned committed paths, never the working tree.
        subprocess.run(
            ["git", "-C", str(source.resolve()), "archive", "--format=tar",
             f"--output={snapshot}", SOURCE_COMMIT, "--", *BUILD_PATHS],
            check=True,
        )
        with tarfile.open(snapshot) as archive:
            archive.extractall(tree, filter="data")
        candidate = scratch / "charter"
        builder = tree / "projects/spv-token/client/build_cli.py"
        subprocess.run([sys.executable, "-I", str(builder), "--output", str(candidate)], check=True)
        original = candidate.read_bytes()
        actual = sha256(original).hexdigest()
        if actual != EXECUTABLE_SHA256:
            raise ValueError(f"Charter executable digest mismatch: {actual}")
        with target.open("xb") as output:
            output.write(original)
            os.fchmod(output.fileno(), 0o755)
        return actual


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-repo", required=True, type=Path,
                        help="local Git checkout containing the documented Charter commit")
    parser.add_argument("--output", required=True, type=Path, help="new executable path")
    args = parser.parse_args()
    try:
        print(build(args.source_repo, args.output))
    except (OSError, ValueError, subprocess.CalledProcessError, tarfile.TarError) as error:
        parser.exit(1, f"Charter build failed: {error}\n")


if __name__ == "__main__":
    main()
