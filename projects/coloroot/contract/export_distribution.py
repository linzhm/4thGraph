"""Export the Coloroot CR03 build sources and approved runtime as separate archives."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo

from fourthgraph.workflow.project_contract import ProjectContract, checked_file


PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parents[1]
TOOLCHAIN_REVISION = "24fa4c60b8d593ddec6c3e732e9be28bffeb6abe"
SETTLEMENT_PROFILE = "versions/v0.1.4/settlement-profile.json"
SOURCE_FILES = (
    "contract/README.md", "contract/build_script.py", "contract/build-inputs.json",
    "contract/cases.json", "contract/project.json", "protocol/__init__.py",
    "protocol/profile.py", "protocol/token.py", SETTLEMENT_PROFILE,
)
COMPILED_FILES = {"script": "template.script", "listing": "template.asm", "module": "holder.wasm",
                  "fixtures": "cases.json"}


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def source_members(package, approved):
    contents = {path: (PROJECT / path).read_bytes() for path in SOURCE_FILES}
    inputs = package["forth_inputs"]
    for path, expected in inputs["source_sha256"].items():
        source = Path(path)
        if source.parent != Path("forth") or source.suffix != ".fth":
            raise ValueError(f"expected a Coloroot Forth source path: {path}")
        contents[path] = (PROJECT / source).read_bytes()
        if digest(contents[path]) != expected:
            raise ValueError(f"source differs from the approved build: {path}")
    if digest(contents[SETTLEMENT_PROFILE]) != inputs["settlement_profile_sha256"]:
        raise ValueError("settlement profile differs from the approved build")
    if digest(contents["contract/cases.json"]) != package["fixtures"]["sha256"]:
        raise ValueError("fixture descriptor differs from the approved build")

    members = {f"projects/coloroot/{path}": data for path, data in contents.items()}
    members["LICENSE"] = (ROOT / "LICENSE").read_bytes()
    provenance = {
        "compiler_version": inputs["compiler_version"],
        "toolchain_revision": TOOLCHAIN_REVISION,
        "wasm_builder": package["wasm_builder"],
        "compiled_manifest_sha256": approved,
        "files": {path: digest(data) for path, data in members.items()},
    }
    members["source-manifest.json"] = (json.dumps(provenance, indent=2, sort_keys=True) + "\n").encode()
    return members


def compiled_members(manifest, approved):
    contract = ProjectContract(manifest, approved)
    package = contract.package
    if (package["profile"], package["template_version"]) != ("coloroot-cr03", "0.1.4"):
        raise ValueError("expected the approved Coloroot CR03 v0.1.4 template package")
    raw = manifest.read_bytes()
    if digest(raw) != approved:
        raise ValueError("manifest changed during export")
    members = {"manifest.json": raw}
    for field, name in COMPILED_FILES.items():
        entry = package[field]
        if entry["file"] != name:
            raise ValueError(f"expected compiled artifact {name}")
        data = checked_file(manifest.parent, entry).read_bytes()
        if len(data) != entry["bytes"] or digest(data) != entry["sha256"]:
            raise ValueError(f"compiled artifact differs from its manifest: {name}")
        members[name] = data
    return package, members


def write_zip(path, members):
    with ZipFile(path, "x") as archive:
        for name, content in sorted(members.items()):
            entry = ZipInfo(name)
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, content)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="built CR03 template manifest")
    parser.add_argument("--approved-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True, help="new directory for both ZIP files")
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists():
        parser.error("output must be a new directory")

    package, compiled = compiled_members(args.manifest.resolve(), args.approved_sha256)
    sources = source_members(package, args.approved_sha256)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as directory:
        staging = Path(directory) / "distribution"
        staging.mkdir()
        write_zip(staging / "coloroot-cr03-forth-source.zip", sources)
        write_zip(staging / "coloroot-cr03-compiled.zip", compiled)
        checksums = [f"{digest(path.read_bytes())}  {path.name}" for path in sorted(staging.iterdir())]
        (staging / "SHA256SUMS").write_text("\n".join(checksums) + "\n", encoding="ascii")
        staging.rename(output)


if __name__ == "__main__":
    main()
