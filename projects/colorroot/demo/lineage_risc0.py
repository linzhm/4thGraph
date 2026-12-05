"""Local succinct receipts using SPV Token's pinned RISC Zero host tools."""

import argparse
from dataclasses import asdict, dataclass, replace
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter


SPV_TOOL_REVISION = "11c919ab9f87de22ddbbb94bf701f61f6ab2d874"
RISC0_VERSION = "3.1.0"
MANIFEST = Path(__file__).resolve().parent / "lineage_guest" / "zkvm" / "Cargo.toml"
TARGET = "riscv32im-risc0-zkvm-elf"
GUEST = "colorroot-lineage-guest"
RENEWAL_GUEST = "colorroot-lineage-renewal-guest"
GUEST_RUSTFLAGS = (
    "-C passes=lower-atomic -C link-arg=-Ttext=0x00200800 "
    "-C link-arg=--fatal-warnings -C panic=abort --cfg getrandom_backend=\"custom\""
)


def _executable(path: Path, label: str) -> Path:
    path = Path(path)
    if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError(f"{label} requires an absolute executable path: {path}")
    return path


@dataclass(frozen=True)
class Risc0Verifier:
    checkpoint_verify: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "checkpoint_verify", _executable(self.checkpoint_verify, "checkpoint_verify"))


@dataclass(frozen=True)
class Risc0Toolchain:
    cargo: Path
    rustc: Path
    guest_rustc: Path
    r0vm: Path
    checkpoint_image: Path
    checkpoint_verify: Path

    def __post_init__(self) -> None:
        for field in self.__dataclass_fields__:
            object.__setattr__(self, field, _executable(getattr(self, field), field))
        if _run(self.r0vm, "--version").strip() != f"risc0-r0vm {RISC0_VERSION}":
            raise ValueError(f"r0vm must be version {RISC0_VERSION}")


@dataclass(frozen=True)
class GuestImage:
    image: Path
    image_id: bytes


@dataclass(frozen=True)
class ReceiptReport:
    image_id: str
    journal_digest: str
    receipt_bytes: int
    native_verify_seconds: float
    prove_seconds: float | None = None


def _run(*command: str | Path, env: dict[str, str] | None = None) -> str:
    settings = os.environ.copy() if env is None else dict(env)
    settings.pop("RISC0_DEV_MODE", None)
    settings.pop("BONSAI_API_URL", None)
    settings.pop("BONSAI_API_KEY", None)
    settings["RISC0_PROVER"] = "local"
    result = subprocess.run(
        command, env=settings, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"{command[0]} exited with {result.returncode}: {result.stderr.strip()}")
    return result.stdout


def _digest_hex(value: bytes, label: str) -> str:
    if not isinstance(value, bytes) or len(value) != 32:
        raise ValueError(f"{label} requires exactly 32 bytes")
    return value.hex()


def _image_id(tools: Risc0Toolchain, image: Path) -> bytes:
    image_id = _run(tools.r0vm, "--elf", image, "--id").strip()
    if re.fullmatch(r"[0-9a-f]{64}", image_id) is None:
        raise RuntimeError("r0vm did not return a canonical image ID")
    return bytes.fromhex(image_id)


def build_guest(tools: Risc0Toolchain, build_dir: Path, *, renewal: bool = False) -> GuestImage:
    """Compile the locked guest and report the image ID for local approval."""
    build_dir = build_dir.resolve()
    build_dir.mkdir(parents=True, exist_ok=True)
    target_dir = build_dir / "target"
    env = os.environ.copy()
    env.pop("CARGO_ENCODED_RUSTFLAGS", None)
    env.pop("RUSTC_WRAPPER", None)
    env.pop("RUSTC_WORKSPACE_WRAPPER", None)
    env.update(
        RUSTC=str(tools.guest_rustc),
        RUSTFLAGS=GUEST_RUSTFLAGS,
        CARGO_TARGET_DIR=str(target_dir),
        PATH=os.pathsep.join((str(tools.rustc.parent), str(tools.guest_rustc.parent), os.defpath)),
    )
    guest = RENEWAL_GUEST if renewal else GUEST
    _run(
        tools.cargo, "build", "--locked", "--release", "--manifest-path", MANIFEST,
        "--target", TARGET, "--bin", guest, env=env,
    )
    image = build_dir / ("renewal-image.bin" if renewal else "image.bin")
    _run(tools.checkpoint_image, target_dir / TARGET / "release" / guest, image)
    return GuestImage(image=image, image_id=_image_id(tools, image))


def verify_receipt(
    tools: Risc0Verifier | Risc0Toolchain,
    receipt: Path,
    approved_image_id: bytes,
    expected_digest: bytes,
) -> ReceiptReport:
    """Verify the succinct receipt against the locally approved guest and statement."""
    image_id = _digest_hex(approved_image_id, "approved image ID")
    digest = _digest_hex(expected_digest, "expected lineage digest")
    output = _run(tools.checkpoint_verify, receipt, image_id, digest)
    match = re.fullmatch(
        r"kind=succinct receipt_bytes=([0-9]+) native_verify_seconds=([0-9]+\.[0-9]+)",
        output.strip(),
    )
    if match is None or int(match[1]) != receipt.stat().st_size:
        raise RuntimeError("checkpoint verifier did not report a valid succinct receipt")
    return ReceiptReport(image_id, digest, int(match[1]), float(match[2]))


def prove_receipt(
    tools: Risc0Toolchain,
    guest: GuestImage,
    witness: bytes,
    destination: Path,
    approved_image_id: bytes,
    expected_digest: bytes,
) -> ReceiptReport:
    """Prove the provided frame and publish bytes only after cryptographic verification."""
    _digest_hex(approved_image_id, "approved image ID")
    _digest_hex(expected_digest, "expected lineage digest")
    if guest.image_id != approved_image_id or _image_id(tools, guest.image) != approved_image_id:
        raise ValueError("guest image differs from the locally approved image ID")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as directory:
        witness_path = Path(directory) / "witness.bin"
        witness_path.write_bytes(witness)
        pending = Path(directory) / "receipt.bin"
        started = perf_counter()
        _run(
            tools.r0vm, "--elf", guest.image, "--initial-input", witness_path,
            "--receipt-kind", "succinct", "--receipt", pending,
        )
        prove_seconds = perf_counter() - started
        report = verify_receipt(tools, pending, approved_image_id, expected_digest)
        pending.replace(destination)
    return replace(report, prove_seconds=prove_seconds)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--toolchain", required=True, type=Path, help="JSON with absolute RISC Zero tool paths")
    commands = parser.add_subparsers(dest="action", required=True)
    build = commands.add_parser("build", help="compile the locked ColorRoot guest")
    build.add_argument("--build-dir", required=True, type=Path)
    build.add_argument("--renewal", action="store_true", help="build the receipt-renewal guest")
    prove = commands.add_parser("prove", help="prove a private lineage witness")
    for field in ("image", "witness", "journal", "receipt"):
        prove.add_argument(f"--{field}", required=True, type=Path)
    prove.add_argument("--approved-image-id", required=True, type=bytes.fromhex)
    args = parser.parse_args()
    try:
        tools = Risc0Toolchain(**json.loads(args.toolchain.read_bytes()))
        if args.action == "build":
            guest = build_guest(tools, args.build_dir, renewal=args.renewal)
            result = {"image": str(guest.image), "image_id": guest.image_id.hex()}
        else:
            result = asdict(prove_receipt(
                tools, GuestImage(args.image.resolve(), args.approved_image_id), args.witness.read_bytes(),
                args.receipt, args.approved_image_id, args.journal.read_bytes(),
            ))
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
