"""Relay approved receipts through the confirmed ColorRoot demonstration lifecycle."""

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
import lzma
import os
from pathlib import Path
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory

from fourthgraph.bsv.transaction import Outpoint, Transaction, hash256

from contract import SUPPLY, BatchSettlementPolicy, open_token_lock, token_output
from lineage import LineagePolicy, check_batch_companion, load_policy
from lineage_inclusion import verify_lineage_inclusion
from lineage_renewal import BASE, RECURSIVE, ParentReceiptClaim, encode_renewal_witness, predecessor_claims, renewal_claim
from settlement_receipt import parse_outpoint


DEMO = Path(__file__).resolve().parent
PROJECT = DEMO.parent
SOURCE = PROJECT.parents[1] / "src"
SETTLEMENT = PROJECT / "versions/v0.1.1"
BASE_ARCHIVE = PROJECT / "versions/v0.1.2"
STAGES = ("issuance", "payment", "respend", "split", "left", "right", "merge")


@dataclass(frozen=True)
class PacketPlan:
    label: str
    transaction: Transaction
    outpoint: Outpoint
    sats: int
    owner: bytes
    inclusion: dict
    parents: tuple[Outpoint, ...]


def load_headers(path: Path) -> dict[int, str]:
    document = json.loads(path.read_bytes())
    if not isinstance(document, dict) or not document:
        raise ValueError("expected a local height-to-block-hash map")
    headers = {}
    for height, block_hash in document.items():
        position = int(height)
        if (str(position) != height or not 0 <= position < 2**32 or not isinstance(block_hash, str)
                or len(block_hash) != 64 or bytes.fromhex(block_hash).hex() != block_hash):
            raise ValueError("invalid height or hash in locally approved headers")
        headers[position] = block_hash
    return headers


def _report(archive: Path) -> dict:
    archived = archive / "regtest.json"
    return json.loads((archived if archived.is_file() else archive / "report.json").read_bytes())


def anchored_headers(archive: Path, pins: dict[int, str]) -> dict[int, str]:
    """Authenticate earlier archived headers by walking backward from local pins."""
    observed = {}
    for case in _report(archive)["cases"].values():
        inclusion = case.get("inclusion") or {}
        if inclusion.get("status") != "verified":
            continue
        height = inclusion["height"]
        header = bytes.fromhex(inclusion["header"])
        if len(header) != 80 or observed.setdefault(height, header) != header:
            raise ValueError("archive contains invalid or conflicting headers at one height")
    trusted = dict(pins)
    for height, block_hash in sorted(pins.items(), reverse=True):
        while height in observed:
            header = observed[height]
            if hash256(header)[::-1].hex() != block_hash or trusted.setdefault(height, block_hash) != block_hash:
                raise ValueError(f"archived header at height {height} disagrees with the pinned chain")
            block_hash = header[4:36][::-1].hex()
            height -= 1
    return trusted


def plans(archive: Path, profile: LineagePolicy, active_headers: dict[int, str],
          through: str) -> tuple[PacketPlan, ...]:
    """Check the archived fixture independently against local header pins before proving."""
    report = _report(archive)
    if (archive / "transactions.json.xz").is_file():
        with lzma.open(archive / "transactions.json.xz", "rt", encoding="utf-8") as raw:
            transactions = json.load(raw)
    else:
        transactions = json.loads((archive / "transactions.json").read_bytes())
    produced = set()
    consumed = set()
    steps = []
    for stage in STAGES[:STAGES.index(through) + 1]:
        case = report["cases"][stage]
        tx = Transaction.parse(bytes.fromhex(transactions[case["txid"]]))
        if tx.txid() != case["txid"]:
            raise ValueError(f"{stage}: case references a different transaction")
        tokens = [(vout, open_token_lock(profile, output)) for vout, output in enumerate(tx.outputs)]
        tokens = [(vout, token) for vout, token in tokens if token is not None]
        if [vout for vout, _ in tokens] != list(range(2 if stage == "split" else 1)):
            raise ValueError(f"{stage}: wrong colored output slots for the fixture")
        if stage == "issuance":
            if (len(tx.inputs) != 2 or Outpoint(tx.inputs[0].txid, tx.inputs[0].vout) != profile.anchor
                    or tokens[0][1].sats != SUPPLY):
                raise ValueError("issuance differs from the locally approved anchor or supply")
            parents = ()
        else:
            expected_inputs = 4 if stage == "merge" else 3
            if len(tx.inputs) != expected_inputs:
                raise ValueError(f"{stage}: wrong input count for the fixture")
            companion = tx.inputs[-1]
            check_batch_companion(profile, Outpoint(companion.txid, companion.vout))
            parents = tuple(Outpoint(item.txid, item.vout) for item in tx.inputs[:-2])
            if any(parent not in produced or parent in consumed for parent in parents) or len(set(parents)) != len(parents):
                raise ValueError(f"{stage}: unrelated or already consumed parent outpoint")
            consumed.update(parents)
        for vout, token in tokens:
            label = f"{stage}-{vout}"
            point = Outpoint(tx.txid_wire(), vout)
            if stage != "issuance":
                expected = report["settlement_receipts"][label]
                if (expected["outpoint"], expected["colored_sats"], bytes.fromhex(expected["owner_key"])) != (
                        point.text(), token.sats, token.owner_key):
                    raise ValueError(f"{label}: archived receiver expectation differs from the actual output")
            verify_lineage_inclusion(tx.serialize(), point, case["inclusion"], active_headers.get)
            steps.append(PacketPlan(label, tx, point, token.sats, token.owner_key, case["inclusion"], parents))
            produced.add(point)
    return tuple(steps)


def _json(path: Path, value) -> None:
    with TemporaryDirectory(dir=path.parent) as scratch:
        temporary = Path(scratch) / "report.json"
        temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        temporary.replace(path)


def _receive(step: PacketPlan, proof: Path, args, block_hash: str) -> tuple[dict, int, str]:
    """Invoke the normal recipient CLI with a fresh working directory and one packet."""
    with TemporaryDirectory(prefix="colorroot-recipient-") as scratch:
        packet = Path(scratch)
        tx_file = packet / "transaction.bin"
        proof_file = packet / "receipt.bin"
        inclusion_file = packet / "inclusion.json"
        headers_file = packet / "local-headers.json"
        tx_file.write_bytes(step.transaction.serialize())
        copyfile(proof, proof_file)
        _json(inclusion_file, step.inclusion)
        _json(headers_file, {step.inclusion["height"]: block_hash})
        image = args.base_image_id if not step.parents else args.renewal_image_id
        command = [sys.executable, str(DEMO / "lineage.py"), "verify",
                   "--profile", str(args.profile), "--transaction", str(tx_file), "--proof", str(proof_file),
                   "--inclusion", str(inclusion_file), "--active-headers", str(headers_file),
                   "--target", step.outpoint.text(), "--expected-sats", str(step.sats),
                   "--expected-owner", step.owner.hex(), "--checkpoint-verify", str(args.checkpoint_verify),
                   "--approved-image-id", image.hex()]
        if step.parents:
            command.extend(("--approved-base-image-id", args.base_image_id.hex()))
        env = {**os.environ, "PYTHONPATH": str(SOURCE)}
        result = subprocess.run(command, cwd=packet, env=env, capture_output=True, text=True, check=False)
        if result.returncode:
            raise ValueError(f"{step.label}: recipient rejected the receipt: {result.stderr.strip()}")
        return json.loads(result.stdout), inclusion_file.stat().st_size, sha256(proof_file.read_bytes()).hexdigest()


def _prove(step: PacketPlan, proof: Path, claims: tuple[ParentReceiptClaim, ...],
           parent_proofs: tuple[Path, ...], profile: LineagePolicy, args) -> dict:
    """Renew from verified receipt claims and the current transaction only."""
    if not all((args.renewal_host, args.r0vm, args.renewal_image)):
        raise ValueError(f"{step.label}: a new proof requires the renewal host, r0vm and renewal image")
    selected = {"policy": profile, "renewal_image_id": args.renewal_image_id, "base_image_id": args.base_image_id}
    witness = encode_renewal_witness(**selected, target=step.outpoint, transaction=step.transaction, parents=claims)
    journal = renewal_claim(**selected, target=step.outpoint, output=step.transaction.outputs[step.outpoint.vout])
    approved = predecessor_claims(**selected, parents=claims)
    with TemporaryDirectory(prefix="colorroot-renewal-") as scratch:
        private = Path(scratch)
        (private / "witness.bin").write_bytes(witness)
        (private / "journal.bin").write_bytes(journal)
        _json(private / "assumptions.json", [
            {"receipt": str(path), "image_id": image.hex(), "journal": digest.hex()}
            for path, (image, digest) in zip(parent_proofs, approved, strict=True)
        ])
        command = [args.renewal_host, "prove", args.r0vm, args.renewal_image, private / "witness.bin",
                   private / "journal.bin", args.renewal_image_id.hex(), proof, private / "assumptions.json"]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode:
            raise RuntimeError(f"{step.label}: renewal host failed: {result.stderr.strip()}")
        return {**json.loads(result.stdout), "private_witness_bytes": len(witness)}


def run_relay(args) -> dict:
    """Publish one verified packet per outpoint and reuse only reverified proofs."""
    profile = load_policy(args.profile)
    if isinstance(profile, BatchSettlementPolicy):
        if args.base_image_id is None or args.active_headers is None:
            raise ValueError("the batched relay requires a locally approved base image ID and archived header pins")
    else:
        if args.base_image_id is None:
            base_profile = json.loads((BASE_ARCHIVE / "lineage-profile.json").read_bytes())
            args.base_image_id = bytes.fromhex(base_profile["guest_image_id"])
        if args.active_headers is None:
            args.active_headers = BASE_ARCHIVE / "trusted-regtest-headers.json"
        if args.base_receipt is None:
            args.base_receipt = BASE_ARCHIVE / "issuance-receipt.bin.xz"
    active = anchored_headers(args.archive, load_headers(args.active_headers))
    steps = plans(args.archive, profile, active, args.through)
    cached = {}
    for step in steps:
        proof = args.output / step.label / "receipt.bin"
        if proof.is_file():
            cached[step.outpoint] = _receive(step, proof, args, active[step.inclusion["height"]])
        elif os.path.lexists(proof):
            raise ValueError(f"{step.label}: receipt destination is occupied by a non-file")
    args.output.mkdir(parents=True, exist_ok=True)
    handoffs = {}
    results = []
    report = {
        "scope": "renewal over signed and mined transactions from an adopted archived regtest chain",
        "through": args.through,
        "steps": results,
        "complete": False,
    }
    for step in steps:
        out = args.output / step.label
        out.mkdir(exist_ok=True)
        proof = out / "receipt.bin"
        block_hash = active[step.inclusion["height"]]
        prior = tuple(handoffs[parent] for parent in step.parents)
        old = step.outpoint in cached
        proving = None
        if step.parents and not old:
            proving = _prove(step, proof, tuple(claim for claim, _, _ in prior),
                             tuple(path for _, path, _ in prior), profile, args)
        if old:
            received, inclusion_bytes, proof_hash = cached[step.outpoint]
        elif step.parents:
            received, inclusion_bytes, proof_hash = _receive(step, proof, args, block_hash)
        else:
            if args.base_receipt is None:
                raise ValueError("a new relay requires an issuance receipt for the approved base image")
            with TemporaryDirectory(dir=out) as scratch:
                candidate = Path(scratch) / "receipt.bin"
                seed = args.base_receipt.read_bytes()
                candidate.write_bytes(lzma.decompress(seed) if args.base_receipt.suffix == ".xz" else seed)
                received, inclusion_bytes, proof_hash = _receive(step, candidate, args, block_hash)
                os.link(candidate, proof)
        if sha256(proof.read_bytes()).hexdigest() != proof_hash:
            raise ValueError(f"{step.label}: local receipt changed after verification")
        raw = step.transaction.serialize()
        (out / "transaction.bin").write_bytes(raw)
        _json(out / "inclusion.json", step.inclusion)
        kind = RECURSIVE if step.parents else BASE
        accepted_point = parse_outpoint(received["outpoint"])
        accepted_output = token_output(profile, bytes.fromhex(received["owner_key"]), received["colored_sats"])
        handoffs[step.outpoint] = ParentReceiptClaim(kind, accepted_point, accepted_output), proof, proof_hash
        packet = {
            "case": step.label,
            "recipient": received,
            "receipt_sha256": proof_hash,
            "parents": [{"outpoint": claim.outpoint.text(), "verified_receipt_sha256": digest}
                        for claim, _, digest in prior],
            "current_tx_bytes": len(raw),
            "inclusion_bytes": inclusion_bytes,
            "recipient_packet_bytes": len(raw) + received["proof_bytes"] + inclusion_bytes,
            "recipient_extra_ancestor_transactions": 0,
            "proof_reused": old,
            "proving": proving,
        }
        results.append(packet)
        _json(out / "report.json", packet)
        _json(args.output / "report.json", report)
        print(f"Verified {step.label} {step.outpoint.text()}", flush=True)
    report["complete"] = True
    _json(args.output / "report.json", report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=SETTLEMENT, help="confirmed settlement demo directory")
    parser.add_argument("--profile", type=Path, help="locally approved settlement profile")
    parser.add_argument("--active-headers", type=Path, help="locally approved archived header pins")
    parser.add_argument("--base-receipt", type=Path, help="issuance receipt for the locally approved base image")
    parser.add_argument("--base-image-id", type=bytes.fromhex, help="locally approved base guest")
    parser.add_argument("--checkpoint-verify", type=Path, required=True)
    parser.add_argument("--through", choices=STAGES, default="merge")
    parser.add_argument("--output", type=Path, required=True, help="write or resume output packets here")
    for name in ("renewal-host", "r0vm", "renewal-image"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--renewal-image-id", type=bytes.fromhex, help="locally approved recursive guest")
    args = parser.parse_args()
    if args.profile is None:
        args.profile = args.archive / "settlement-profile.json"
    if args.through != "issuance" and args.renewal_image_id is None:
        parser.error("renewal requires a locally approved image ID")
    for name, value in vars(args).items():
        if isinstance(value, Path):
            setattr(args, name, value.resolve())
    try:
        run_relay(args)
    except (KeyError, OSError, RuntimeError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
