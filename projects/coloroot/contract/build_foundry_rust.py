"""Compile the existing Coloroot Forth template and pair it with an opt-in Rust guest."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from fourthgraph.bsv.artifacts import ANCHORS, script_listing
from fourthgraph.workflow.project_contract import ABI, validated_template_slots
from projects.coloroot.contract.build_foundry_v1 import CR03_LOCK_SHA256, HERE, ROOT
from projects.coloroot.contract.build_script import build
from tools.build_project_contract import describe

GUEST = HERE / "foundry-v1-rust"
WASM_SOURCES = (
    GUEST / "Cargo.toml", GUEST / "Cargo.lock", GUEST / "src/lib.rs",
    ROOT / "sdk/rust/Cargo.toml", ROOT / "sdk/rust/src/lib.rs",
    ROOT / "sdk/rust/src/contract_abi.rs",
)


def build_package(output: Path, toolchain: str | None = None) -> dict:
    # This opt-in Rust candidate is not an approved Go rebuild. The historical
    # lock is checked below; its own manifest and module must be approved by digest.
    output = output.resolve()
    if output.exists():
        raise FileExistsError(f"select a new output directory: {output}")
    lock, inputs = build()
    if sha256(lock).hexdigest() != CR03_LOCK_SHA256:
        raise ValueError("the Forth build differs from the approved historical CR03 lock")
    spec = json.loads((HERE / "foundry-v1/project.json").read_bytes())
    parameters = validated_template_slots(spec["parameters"], len(lock))
    if parameters != inputs["template_parameters"]:
        raise ValueError("compiled holder slot differs from the project declaration")
    cargo = ["cargo"] + (["+" + toolchain] if toolchain else [])
    rustc = ["rustc"] + (["+" + toolchain] if toolchain else [])
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="coloroot-rust-v1-", dir=output.parent) as directory:
        root = Path(directory)
        bundle = root / "bundle"
        bundle.mkdir()
        raw = bundle / "template.script"
        raw.write_bytes(lock)
        listing = bundle / "template.asm"
        anchors = []
        with listing.open("w", encoding="ascii") as stream:
            for op in script_listing(lock):
                stream.write(f'{op["offset"]:06x}  {op["op"]} {op.get("data_hex", "")}'.rstrip() + "\n")
                if op["op"] in ANCHORS:
                    anchors.append(op)
        env = {**os.environ, "COLOROOT_CR03_FORTH_LOCK": str(raw),
               "CARGO_ENCODED_RUSTFLAGS": f"--remap-path-prefix={ROOT}=/4thGraph"}
        target = root / "target"
        subprocess.run([*cargo, "build", "--offline", "--locked", "--release",
                        "--target", "wasm32-wasip1", "--target-dir", target,
                        "--manifest-path", GUEST / "Cargo.toml"],
                       cwd=ROOT, env=env, check=True)
        module, fixtures = bundle / spec["module"], bundle / "cases.json"
        shutil.copyfile(target / "wasm32-wasip1/release/coloroot_contract.wasm", module)
        shutil.copyfile(HERE / "cases.json", fixtures)
        manifest = {
            "abi": ABI, **spec, "script": describe(raw), "anchors": anchors,
            "listing": describe(listing), "module": describe(module),
            "fixtures": describe(fixtures), "forth_inputs": inputs,
            "wasm_builder": subprocess.check_output([*rustc, "--version"], text=True).strip(),
            "wasm_sources": {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest()
                             for p in WASM_SOURCES},
        }
        (bundle / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True)+"\n", encoding="utf-8")
        # Neither toolchain selection nor the result changes any approved default.
        if output.exists():
            raise FileExistsError(f"output created while building: {output}")
        bundle.rename(output)
    return describe(output / "manifest.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rust-toolchain", help="an installed toolchain with a matching wasm32-wasip1 target")
    args = parser.parse_args()
    print(json.dumps(build_package(args.output, args.rust_toolchain), indent=2))


if __name__ == "__main__":
    main()
