"""Use the SPV Token companion to prove a ColorRoot test spend's ForkID ALL view."""

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from fourthgraph.bsv.pushtx import PUBLIC
from fourthgraph.bsv.script import asm, is_compressed_public_key, push
from projects.coloroot.protocol.spend import UTXO
from fourthgraph.bsv.transaction import Input, Transaction, amount, blob, hash256, preimage_all


SPV_REVISION = "2a446174146e424d3b3153c06b69f2e7b14a3299"
LINKER_REVISION = "51645882ee4af490c303a714197d1181af29165b"
PHASE_ONE_SHA256 = "5e14d0c7d096592a2ced33a8a8a331ca9ded1f805f78c1d4cd637aad28b15ab4"
PUBLIC_FIELDS = ("policy_hash_hi128", "policy_hash_lo128", "forkid_all_digest_hi128", "forkid_all_digest_lo128")
BACKEND = Path(__file__).resolve().parent / "proof/backend.py"


@dataclass(frozen=True)
class ProofTools:
    spv_checkout: Path
    linker_checkout: Path
    circom: Path
    snarkjs: Path
    ptau: Path


@dataclass(frozen=True)
class ProofMaterial:
    preimage: bytes
    packet: bytes
    public_signals: tuple[str, ...]
    proof_sha256: str


@dataclass(frozen=True)
class Build:
    output: Path
    tools: ProofTools
    policy_digest: bytes
    companion_sats: int
    verifier_lock: bytes
    script_code: bytes
    verifier_field_hash: bytes

    def prove(self, draft: Transaction, companion: UTXO, *, label: str) -> ProofMaterial:
        """Prove the body whose final vin will spend the exact companion output."""
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", label):
            raise ValueError("proof label must be a simple directory name")
        count = len(draft.inputs)
        if count not in (3, 4) or draft.version != 2 or draft.locktime != 0:
            raise ValueError("expected a version-2, zero-locktime spend with three or four inputs")
        if any(txin.sequence != 0xffffffff for txin in draft.inputs):
            raise ValueError("the test companion requires final sequences")
        points = tuple(txin.outpoint() for txin in draft.inputs)
        if len(set(points)) != count:
            raise ValueError("each actual prevout may appear once")
        if type(companion.vout) is not int or not 0 <= companion.vout < len(companion.parent.outputs):
            raise ValueError("companion output index is out of range")
        if (draft.inputs[-1].txid != companion.outpoint.txid or draft.inputs[-1].vout != companion.vout
                or companion.output.value != self.companion_sats or companion.output.script != self.verifier_lock):
            raise ValueError("last input does not select the approved companion output")

        view = preimage_all(draft, count - 1, self.companion_sats, self.script_code)
        if len(view) != 227:
            raise ValueError("unexpected compact ForkID preimage width")
        signals = _limbs(self.policy_digest + hash256(view))
        case = self.output / "proofs" / label
        case.mkdir(parents=True)
        witness = case / "input.json"
        _write(witness, {
            **dict(zip(PUBLIC_FIELDS, signals, strict=True)),
            "preimage": list(view),
            "ordered_prevouts": list(b"".join(points).ljust(144, b"\0")),
            "four_inputs": int(count == 4),
        })
        _run("prove", self.tools, self.output, witness)
        report = json.loads((case / "verification.json").read_bytes())
        if (tuple(report["public_signals"]) != signals or report["verified_by_snarkjs"] is not True):
            raise ValueError("the proof's public inputs differ from the locally recomputed statement")
        return ProofMaterial(view, (case / "proof-packet.script").read_bytes(), signals, report["proof_sha256"])


def _limbs(raw):
    return tuple(str(int.from_bytes(raw[i:i + 16], "big")) for i in range(0, len(raw), 16))


def _write(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _check_checkout(directory, revision):
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=directory, text=True).strip()
    clean = not subprocess.check_output(["git", "status", "--porcelain"], cwd=directory, text=True)
    if head != revision or not clean:
        raise ValueError(f"use a clean checkout at {revision}: {directory}")


def _run(operation, tools, directory, parameters):
    # Import the #240 compiler and verifier in a separate interpreter so the
    # ColorRoot application's 4thGraph package version cannot shadow them.
    command = [sys.executable, str(BACKEND), operation,
               "--directory", str(directory), "--parameters", str(parameters),
               "--spv", str(tools.spv_checkout), "--toolchain", str(tools.linker_checkout),
               "--circom", str(tools.circom), "--snarkjs", str(tools.snarkjs), "--ptau", str(tools.ptau),
               "--ptau-sha256", PHASE_ONE_SHA256]
    result = subprocess.run(command, cwd=tools.linker_checkout, text=True, capture_output=True,
                            env={**os.environ, "PYTHONPATH": str(tools.linker_checkout / "src")})
    if result.returncode:
        raise ValueError(f"SPV Token companion {operation} failed: {result.stdout}{result.stderr}")


def setup(*, output: Path, tools: ProofTools, public_key: bytes, policy_digest: bytes,
          companion_sats: int) -> Build:
    """Build one disposable test key and companion lock for both supported shapes."""
    if not is_compressed_public_key(public_key) or type(policy_digest) is not bytes or len(policy_digest) != 32:
        raise ValueError("expected a compressed companion key and a 32-byte local policy digest")
    amount(companion_sats)
    tools = ProofTools(Path(tools.spv_checkout).resolve(), Path(tools.linker_checkout).resolve(),
                       Path(tools.circom).resolve(), Path(tools.snarkjs).resolve(), Path(tools.ptau).resolve())
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(f"proof setup requires a fresh directory: {output}")
    _check_checkout(tools.spv_checkout, SPV_REVISION)
    _check_checkout(tools.linker_checkout, LINKER_REVISION)
    code = push(public_key) + asm("OP_CHECKSIGVERIFY") + push(PUBLIC) + asm("OP_CHECKSIG")

    def template(count):
        tx = Transaction((Input(bytes(32), 0),) * count, ())
        return preimage_all(tx, count - 1, companion_sats, code)

    context = template(3) + template(4)[36:68]
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="colorroot-proof-setup-", dir=output.parent) as temporary:
        parameters = Path(temporary) / "parameters.json"
        _write(parameters, {"policy_digest": policy_digest.hex(), "verifier_key": public_key.hex(),
                            "binding_key": PUBLIC.hex(), "script_code": code.hex(),
                            "circuit_context": context.hex(), "companion_sats": companion_sats})
        _run("build", tools, output, parameters)
    lock = (output / "verifier.script").read_bytes()
    return Build(output, tools, policy_digest, companion_sats, lock, code, sha256(blob(lock)).digest())
