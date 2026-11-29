"""Bundle an installed 4thGraph wheel and the pinned chain-gang engine."""

import argparse
from hashlib import sha256
from importlib.metadata import distribution, distributions
import json
import os
from pathlib import Path
import platform
from shutil import copyfile, make_archive
import subprocess
import sys
import sysconfig
from zipfile import ZipFile

from fourthgraph import PROJECT_VERSION
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.provenance import source_digests, source_fingerprint

ROOT = Path(__file__).resolve().parents[2]
TARGETS = {("Linux", "x86_64"): "linux-x86_64", ("Darwin", "arm64"): "macos-arm64"}


def digest(data):
    return sha256(data).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def build(wheel, output, revision):
    system, arch = platform.system(), platform.machine()
    if (system, arch) not in TARGETS:
        raise ValueError(f"unsupported native target {system} {arch}")
    revision_here = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    dirty = subprocess.check_output(["git", "status", "--porcelain", "--", "src/fourthgraph", "pyproject.toml"],
                                    cwd=ROOT, text=True)
    if revision_here != revision or dirty:
        raise ValueError("build the executable from the wheel's clean source revision")
    with ZipFile(wheel) as installed:
        sources = {name.removeprefix("fourthgraph/"): digest(installed.read(name))
                   for name in installed.namelist()
                   if name.startswith("fourthgraph/") and name.endswith((".py", ".fth"))}
    package = ROOT / "src/fourthgraph"
    checkout_sources = {path.relative_to(package).as_posix(): digest(path.read_bytes())
                        for path in package.rglob("*") if path.suffix in (".py", ".fth") and path.is_file()}
    if sources != checkout_sources or sources != source_digests(suffixes=(".py", ".fth")):
        raise ValueError("install the supplied compiler wheel in this environment before bundling")
    engine = chain_metadata()
    if engine["commit"] != CONTEXT_PIN:
        raise ValueError("install the pinned chain-gang directly from tools/requirements-chronicle.txt")

    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError("use an empty binary output directory")
    work = output / "build"
    work.mkdir()
    fingerprints = work / "_build_sources.json"
    write_json(fingerprints, sources)
    launcher = work / "launcher.py"
    launcher.write_text("from fourthgraph.cli import main\n\nraise SystemExit(main())\n", encoding="utf-8")
    environment = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--name", "4thgraph",
        "--workpath", str(work / "pyinstaller"), "--specpath", str(work / "spec"),
        "--distpath", str(output), "--collect-data", "fourthgraph", "--copy-metadata", "tx-engine",
        "--add-data", f"{fingerprints}:fourthgraph", str(launcher),
    ], cwd=work, env=environment, check=True)

    bundle = output / "4thgraph"
    licenses = bundle / "licenses"
    licenses.mkdir()
    copyfile(ROOT / "LICENSE", licenses / "4thGraph.txt")
    copyfile(Path(sysconfig.get_path("stdlib")) / "LICENSE.txt", licenses / "CPython.txt")
    for package in distributions():
        for relative in package.files or ():
            if relative.name.upper().startswith(("LICENSE", "COPYING", "NOTICE")) and not relative.name.endswith(".py"):
                source = package.locate_file(relative)
                if source.is_file():
                    copyfile(source, licenses / f"{package.metadata['Name']}-{relative.name}")
    build_info = {"compiler_version": PROJECT_VERSION, "source_revision": revision,
                  "compiler_source_sha256": source_fingerprint(), "wheel_sha256": digest(wheel.read_bytes()),
                  "target": TARGETS[system, arch], "build_platform": platform.platform(),
                  "python": platform.python_version(), "pyinstaller": distribution("pyinstaller").version,
                  "engine": engine}
    write_json(bundle / "build-manifest.json", build_info)
    (bundle / "README.txt").write_text(
        "Run ./4thgraph --help from this directory or call its absolute path.\n"
        "Keep the executable and _internal together.\n"
        "Use ./4thgraph validate-spend REQUEST.json to check inputs at supplied heights.\n", encoding="utf-8")
    filename = f"4thgraph-{PROJECT_VERSION}-{revision[:12]}-{TARGETS[system, arch]}"
    archive = Path(make_archive(str(output / filename), "gztar", root_dir=output, base_dir="4thgraph"))
    (output / f"{archive.name}.sha256").write_text(f"{digest(archive.read_bytes())}  {archive.name}\n", encoding="ascii")
    return archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--revision", required=True, help="full source commit used to build the wheel")
    args = parser.parse_args()
    if len(args.revision) != 40 or any(char not in "0123456789abcdef" for char in args.revision):
        parser.error("expected a full lowercase Git commit")
    print(build(args.wheel.resolve(), args.output.resolve(), args.revision))


if __name__ == "__main__":
    main()
