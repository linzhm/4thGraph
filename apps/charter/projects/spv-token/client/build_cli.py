"""Build a deterministic executable archive from the checked-out project sources."""

import argparse
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


MAIN = """from pathlib import Path
import sys
from zipfile import Path as ArchivePath

archive = Path(sys.argv[0]).resolve()
project = "projects/spv-token/"
sys.path[:0] = [str(archive / path) for path in (
    project + "client", "", project + "reference", project + "recursion",
    "projects/groth16/reference",
)]
from spv_token_cli import main
raise SystemExit(main(ArchivePath(archive, project)))
"""

MODULE_DIRS = (
    "projects/spv-token/client",
    "projects/spv-token/reference",
    "projects/spv-token/recursion",
    "projects/groth16/reference",
    "shared",
)
DEMO_DIR = "projects/spv-token/fixtures/two-slot-lifecycle-regtest"


def member(archive, name, data):
    archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)


def build(root, target):
    source = [p for directory in MODULE_DIRS for p in (root / directory).glob("*.py")
              if not p.name.startswith(("test_", "run_", "build_"))]
    demo = root / DEMO_DIR
    source.extend((demo / "packets.json.xz", demo / "summary.json", *demo.glob("*-proof.json")))
    with target.open("xb") as stream:
        stream.write(b"#!/usr/bin/env python3\n")
        with ZipFile(stream, "w") as archive:
            member(archive, "__main__.py", MAIN)
            member(archive, "shared/__init__.py", b"")
            for path in sorted(source):
                member(archive, path.relative_to(root).as_posix(), path.read_bytes())
    target.chmod(0o755)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sha256", action="store_true", help="print the SHA-256 of the built executable")
    args = parser.parse_args()
    build(Path(__file__).resolve().parents[3], args.output)
    if args.sha256:
        print(sha256(args.output.read_bytes()).hexdigest())
