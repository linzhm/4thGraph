"""Build the checked-in V8 provenance tools on Apple Silicon."""

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import platform
from shutil import copy2, copyfile
import subprocess
import tarfile
from tempfile import TemporaryDirectory


CRATE = Path(__file__).resolve().parents[1] / "fourthgraph/lineage_snark/recursive_bid"
HOST_TOOLCHAIN = "1.94.1-aarch64-apple-darwin"
GUEST_TARGET = "riscv32im-risc0-zkvm-elf"
GUEST_ARCHIVE_SHA256 = "85070d82aebbe8e1027e75f2cd0c781f5c82c0ae7e06697218be9d8b71dec15d"
ENGINE_ARCHIVE_SHA256 = "3b50b0393b8e4158e7129add4cfe0cbc536e994b5abc6a3a435e1e6b841c0990"
GUEST_FLAGS = ('-C passes=lower-atomic -C link-arg=-Ttext=0x00200800 '
               '-C link-arg=--fatal-warnings -C panic=abort --cfg getrandom_backend="custom"')


def _digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _extract(archive, digest, directory):
    staged = directory.with_suffix(".tar.gz")
    copyfile(archive, staged)
    with staged.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError(f"unexpected archive digest for {archive.name}")
        stream.seek(0)
        directory.mkdir()
        with tarfile.open(fileobj=stream, mode="r:gz") as source:
            source.extractall(directory, filter="data")
    staged.unlink()


def _build(target, env, jobs, *args):
    subprocess.run(["rustup", "run", HOST_TOOLCHAIN, "cargo", "build", "--locked", "--offline", "-j", str(jobs),
                    "--target-dir", str(target), *args], cwd=CRATE, env=env, check=True)


def _sources():
    files = [CRATE / "Cargo.toml", CRATE / "Cargo.lock", *(CRATE / "src").rglob("*.rs")]
    return {str(path.relative_to(CRATE)): _digest(path) for path in files}


def build(output, guest_archive, engine_archive, *, jobs, with_wrapper, expected_image, gated_v8=False):
    if (platform.system(), platform.machine()) != ("Darwin", "arm64"):
        raise ValueError("these pinned V8 tool archives require Apple Silicon macOS")
    output = output.resolve()
    if output.exists() or jobs < 1:
        raise ValueError("choose a new output directory and a positive job count")
    if expected_image is not None:
        decoded = bytes.fromhex(expected_image)
        if len(decoded) != 32 or decoded.hex() != expected_image:
            raise ValueError("expected a 32-byte lowercase image identifier")

    env = os.environ.copy()
    for key in ("RUSTC", "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", "RUSTFLAGS",
                "CARGO_ENCODED_RUSTFLAGS", "CARGO_BUILD_TARGET", "RISC0_DEV_MODE"):
        env.pop(key, None)
    sources = _sources()
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="yns-v8-", dir=output.parent) as temporary:
        work = Path(temporary).resolve()
        guest, engine, package = work / "guest", work / "engine", work / "package"
        _extract(guest_archive, GUEST_ARCHIVE_SHA256, guest)
        _extract(engine_archive, ENGINE_ARCHIVE_SHA256, engine)
        package.mkdir()

        native_target, guest_target = work / "native-target", work / "guest-target"
        host, guest_bin = "direct-namespace-fixed", "direct-namespace-fixed-guest"
        flags = ("--features", "gated-v8") if gated_v8 else ()
        _build(native_target, env, jobs, *flags, "--bin", host)
        copy2(native_target / "debug" / host, package / host)
        if with_wrapper:
            _build(native_target, {**env, "RISC0_SKIP_BUILD_KERNELS": "1"}, jobs,
                   "--features", "groth16-wrap", "--bin", "groth16-wrap")
            copy2(native_target / "debug/groth16-wrap", package / "groth16-wrap")
        guest_env = {**env, "RUSTC": str(guest / "bin/rustc"), "RUSTFLAGS": GUEST_FLAGS,
                     "PATH": f'{guest / "bin"}{os.pathsep}{env["PATH"]}'}
        _build(guest_target, guest_env, jobs, *flags, "--release", "--target", GUEST_TARGET, "--bin", guest_bin)
        copy2(guest_target / GUEST_TARGET / "release" / guest_bin, package / guest_bin)
        copy2(engine / "r0vm", package / "r0vm")

        image_file = package / "image-id.bin"
        subprocess.run([str(package / host), "image-id", str(package / guest_bin), str(image_file)], env=env, check=True)
        image = image_file.read_bytes()
        if len(image) != 32:
            raise ValueError("invalid image identifier from the native host")
        if expected_image is not None and image.hex() != expected_image:
            raise ValueError(f"rebuilt image {image.hex()} differs from the expected image")

        if _sources() != sources:
            raise ValueError("proof sources changed during the build")
        profile = "yns.direct-fixed-provenance-v8" + ("-gated" if gated_v8 else "")
        manifest = {"profile": profile, "image_id": image.hex(),
                    "host_toolchain": HOST_TOOLCHAIN, "guest_target": GUEST_TARGET,
                    "guest_archive_sha256": GUEST_ARCHIVE_SHA256, "engine_archive_sha256": ENGINE_ARCHIVE_SHA256,
                    "sources": sources,
                    "files": {path.name: {"sha256": _digest(path), "bytes": path.stat().st_size}
                              for path in package.iterdir()}}
        (package / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        package.rename(output)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--guest-archive", required=True, type=Path)
    parser.add_argument("--engine-archive", required=True, type=Path)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--gated-v8", action="store_true", help="experimental 16 MiB transaction frames")
    parser.add_argument("--with-wrapper", action="store_true")
    parser.add_argument("--expected-image-id", help="require equality with an independently selected image ID")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        manifest = build(args.output, args.guest_archive, args.engine_archive, jobs=args.jobs,
                         with_wrapper=args.with_wrapper, expected_image=args.expected_image_id,
                         gated_v8=args.gated_v8)
    except (OSError, ValueError, subprocess.CalledProcessError, tarfile.TarError) as error:
        parser.exit(2, f"YNS proof build: {error}\n")
    print(json.dumps(manifest, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
