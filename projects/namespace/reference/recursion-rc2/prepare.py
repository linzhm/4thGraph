"""Materialize a disposable rc2 project without changing the 0.5.3 checkout."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile

HERE = Path(__file__).resolve().parent
REV = "3a69ba61f713c8400b14eb3d8f0e52caa13512c7"
SHA = "24622f5773a6439e629eb0bbeea0a3abe04d231f23884048fe3755f608dad37e"


def prepare(source, work):
    if hashlib.sha256(source.read_bytes()).hexdigest() != SHA:
        raise ValueError("unexpected official recursion archive")
    work.mkdir()
    with tarfile.open(source, "r:gz") as archive:
        archive.extractall(work, filter="data")
    (work / ("Plonky3-recursion-" + REV)).rename(work / "upstream")
    candidate = work / "candidate"
    shutil.copytree(HERE.parent / "base-air/src", candidate / "src")
    shutil.copytree(HERE.parent / "fixtures/claim-v11", work / "fixtures/claim-v11")
    outer = work / "outer"
    outer.mkdir()
    for name in ("Cargo.toml", "Cargo.lock"):
        shutil.copyfile(HERE / name, outer / name)
    # The inner profile commits the original lock before the outer driver
    # named its already-transitive table prover directly. Preserve that digest.
    lock = (outer / "Cargo.lock").read_text()
    marker = ' "p3-circuit",\n "p3-circuit-prover",\n "p3-commit",'
    pos = lock.index(marker, lock.index('name = "namespace-v11-base-air"'))
    inner = lock[:pos] + lock[pos:].replace(' "p3-circuit-prover",\n', '', 1)
    (candidate / "Cargo.lock").write_text(inner)
    subprocess.run(["git", "apply", "--no-index", "--unidiff-zero", str(HERE / "migration.patch")],
                   cwd=candidate, check=True)
    shutil.copyfile(HERE / "recursive.rs", candidate / "src/transfer_binding/recursive.rs")


if __name__ == "__main__":
    prepare(*map(Path, sys.argv[1:]))
