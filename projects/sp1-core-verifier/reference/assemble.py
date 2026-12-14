"""Assemble the compact zeta fixture from immutable local Git objects, without fetching."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

ARCHIVE = "edbe4cba7c094c494f17e4828453fb8c499a254d"
PROJECT = Path("projects/sp1-core-verifier")
REFERENCE = Path(__file__).resolve().parent
ROOT = REFERENCE.parents[2]
OFFLINE_GIT = {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""}
FILES = (
    "forth/core-prefix.fth",
    "forth/poseidon2.fth",
    "forth/quotient-transcript.fth",
    "forth/round-constants.fth",
    "forth/zeta-transcript.fth",
    "reference/measure_pass_matrix.py",
    "reference/measure_quotient.py",
    "reference/verify.py",
    "tests/test_zeta.py",
    "versions/v0.1.0/fibonacci.core",
    "versions/v0.1.0/profile.json",
    "versions/v0.2.0/chip-order.json",
    "versions/v0.2.0/host-oracle.json",
    "versions/v0.4.0/independent-host-oracle.json",
    "versions/v0.5.0/host-zeta.json",
    "versions/v0.5.0/shared-replay.json",
)
FOUR_PASS_FILES = (
    "reference/check_acceptance.py",
    "reference/shared_replay.py",
    "tests/test_alpha.py",
    "versions/v0.1.0/fibonacci.elf",
    "versions/v0.1.0/host-oracle.json",
    "versions/v0.3.0/measurement.json",
    "versions/v0.3.0/script-replay.json",
    "versions/v0.4.0/acceptance.json",
    "versions/v0.4.0/encoding-roundtrip.json",
    "versions/v0.4.0/pass-matrix.json",
    "versions/v0.5.0/script-replay.json",
)


def git_blob(path):
    return subprocess.check_output(
        ["git", "-C", str(ROOT), "cat-file", "blob", f"{ARCHIVE}:{PROJECT / path}"],
        env=OFFLINE_GIT,
    )


def assemble(output, *, four_pass=False):
    if output.exists():
        raise FileExistsError(f"output already exists: {output}")
    if subprocess.run(
        ["git", "-C", str(ROOT), "cat-file", "-e", f"{ARCHIVE}^{{commit}}"],
        env=OFFLINE_GIT, capture_output=True,
    ).returncode:
        raise ValueError(
            f"requires archive {ARCHIVE}; retrieve refs/pull/457/head through normal repository access",
        )
    with TemporaryDirectory(prefix="4thgraph-sp1-zeta-") as directory:
        assembly = Path(directory)
        source = assembly / PROJECT
        for path in FILES + (FOUR_PASS_FILES if four_pass else ()):
            destination = source / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(git_blob(path))
        patch_name = "four-pass-zeta.patch" if four_pass else "compact-zeta.patch"
        patch = REFERENCE.parent / "patches" / patch_name
        subprocess.run(["git", "apply", "--no-index", "--unidiff-zero", str(patch)], cwd=assembly, check=True)
        if four_pass:
            shutil.copytree(REFERENCE / "evidence-v0.6.0", source / "versions/v0.6.0")
        else:
            shutil.copy2(REFERENCE / "measure_zeta_layouts.py", source / "reference")
            shutil.copytree(REFERENCE / "evidence", source / "reference/evidence")
        output.parent.mkdir(parents=True, exist_ok=True)
        # Refuse to replace another directory, including one created while assembling.
        output.mkdir()
        for entry in assembly.iterdir():
            shutil.move(entry, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--four-pass", action="store_true", help="assemble the 16-layout v0.6.0 candidate")
    args = parser.parse_args()
    assemble(args.output.resolve(), four_pass=args.four_pass)
