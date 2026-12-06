"""Prepare a new ColorRoot receipt from the actual colored inputs' prior receipts."""

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from fourthgraph.bsv.native_payments import p2pkh_lock
from fourthgraph.bsv.transaction import Outpoint, Output, Transaction, amount, hash256

from contract import token_output
from lineage import (
    MAX_TX_BYTES, MAX_WITNESS_BYTES, LineagePolicy, _field, _outpoint_wire, check_batch_companion,
    load_policy, open_lineage_token, policy_script_code, receipt_claim,
)
from projects.coloroot.protocol.managed import ManagedSettlementPolicy, managed_token_output
from projects.coloroot.protocol.profile import parse_outpoint


WITNESS_DOMAIN = b"ColorRoot/renewal-witness/v1\0"
CLAIM_DOMAIN = b"ColorRoot/renewed-lineage/v1\0"
BASE = 0
RECURSIVE = 1


@dataclass(frozen=True)
class ParentReceiptClaim:
    """The exact colored TxOut authenticated by an available predecessor receipt."""

    kind: int
    outpoint: Outpoint
    output: Output


@dataclass(frozen=True)
class ParentReceipt:
    """An ordered predecessor claim and the receipt that must prove it."""

    claim: ParentReceiptClaim
    path: Path


def _checked_images(renewal_image_id: bytes, base_image_id: bytes) -> bytes:
    if any(type(image) is not bytes or len(image) != 32 for image in (renewal_image_id, base_image_id)):
        raise ValueError("approved renewal and base image IDs must be 32 raw bytes")
    if renewal_image_id == base_image_id:
        raise ValueError("approved renewal and base image IDs must differ")
    return renewal_image_id + base_image_id


def _renewed_claim(images: bytes, claim: bytes) -> bytes:
    return hash256(CLAIM_DOMAIN + images + claim)


def renewal_claim(*, policy: LineagePolicy, target: Outpoint, output: Output,
                  renewal_image_id: bytes, base_image_id: bytes) -> bytes:
    """Derive the expected renewal journal from the exact received TxOut."""
    images = _checked_images(renewal_image_id, base_image_id)
    return _renewed_claim(images, receipt_claim(policy, target, output))


def _parent_openings(policy, parents):
    if len(parents) not in (1, 2):
        raise ValueError("renewal requires one or two colored predecessor claims")
    seen = set()
    opened = []
    for parent in parents:
        if not isinstance(parent, ParentReceiptClaim) or type(parent.kind) is not int or parent.kind not in (BASE, RECURSIVE):
            raise ValueError("unsupported predecessor receipt kind")
        point = _outpoint_wire(parent.outpoint)
        if point in seen or parent.outpoint == policy.anchor:
            raise ValueError("predecessor must identify a distinct colored outpoint")
        seen.add(point)
        token = open_lineage_token(policy, parent.output)
        if token is None:
            raise ValueError("predecessor output is not a canonical ColorRoot coin")
        opened.append(token)
    return tuple(opened)


def predecessor_claims(*, policy: LineagePolicy, parents: tuple[ParentReceiptClaim, ...],
                       renewal_image_id: bytes, base_image_id: bytes) -> tuple[tuple[bytes, bytes], ...]:
    """Derive the required predecessor image ID and journal for each receipt in vin order."""
    images = _checked_images(renewal_image_id, base_image_id)
    _parent_openings(policy, parents)
    required = []
    for parent in parents:
        claim = receipt_claim(policy, parent.outpoint, parent.output)
        if parent.kind == BASE:
            required.append((base_image_id, claim))
        else:
            required.append((renewal_image_id, _renewed_claim(images, claim)))
    return tuple(required)


def _colored_outputs(policy, transaction):
    colored = []
    for output in transaction.outputs:
        token = open_lineage_token(policy, output)
        if token is None:
            break
        colored.append(token)
    change = transaction.outputs[len(colored):]
    if change:
        script = change[0].script
        if (len(change) != 1 or change[0].value <= 0 or len(script) != 25
                or p2pkh_lock(script[3:23]) != script):
            raise ValueError("invalid ordinary change output")
    return colored


def encode_renewal_witness(*, policy: LineagePolicy, target: Outpoint, transaction: Transaction,
                           parents: tuple[ParentReceiptClaim, ...], renewal_image_id: bytes,
                           base_image_id: bytes) -> bytes:
    """Encode the finalized payment and parent openings for the shared recursive prover.

    The transport supplies the actual predecessor receipts separately. Their
    image and journal pairs come from ``predecessor_claims``. Adopted-chain
    inclusion establishes the actual sponsor, companion and signatures.
    """
    images = _checked_images(renewal_image_id, base_image_id)
    target_wire = _outpoint_wire(target)
    identity = policy.identity()
    raw = transaction.serialize()
    if len(raw) > MAX_TX_BYTES or hash256(raw) != target.txid:
        raise ValueError("renewal target does not match a transaction in the ColorRoot proof profile")
    inputs = transaction.inputs
    points = tuple(Outpoint(txin.txid, txin.vout) for txin in inputs)
    if (transaction.version != 2 or transaction.locktime != 0 or len(points) not in (3, 4)
            or len(set(points)) != len(points) or policy.anchor in points
            or any(not txin.script or txin.sequence != 0xffffffff for txin in inputs)):
        raise ValueError("renewal requires distinct finalized transfer inputs")
    check_batch_companion(policy, points[-1])
    colored_in = _parent_openings(policy, parents)
    if tuple(parent.outpoint for parent in parents) != points[:-2]:
        raise ValueError("predecessors must match all actual colored input outpoints in vin order")
    colored_out = _colored_outputs(policy, transaction)
    if (len(colored_in), len(colored_out)) not in ((1, 1), (1, 2), (2, 1)):
        raise ValueError("unsupported renewed ColorRoot shape")
    if target.vout >= len(colored_out):
        raise ValueError("renewal target must select a colored output")
    if sum(token.sats for token in colored_in) != sum(token.sats for token in colored_out):
        raise ValueError("renewal does not conserve colored satoshis")

    managed = isinstance(policy, ManagedSettlementPolicy)
    if managed and any(token.frozen for token in (*colored_in, *colored_out)):
        before, after = colored_in[0], colored_out[0]
        if (len(colored_in) != 1 or len(colored_out) != 1 or before.frozen == after.frozen
                or before.owner_key != after.owner_key):
            raise ValueError("CR04 management must toggle one output without changing its holder or amount")

    openings = b"".join(bytes([parent.kind]) + amount(token.sats) + token.owner_key
                        + (bytes([token.frozen]) if managed else b"")
                        for parent, token in zip(parents, colored_in, strict=True))
    body = WITNESS_DOMAIN + images + identity + target_wire + _field(policy_script_code(policy)) + _field(raw) + openings
    if len(body) > MAX_WITNESS_BYTES:
        raise ValueError("renewal witness exceeds the ColorRoot proof profile")
    return _field(body)


def _renewal_material(*, policy: LineagePolicy, target: Outpoint, transaction: Transaction,
                      parents: tuple[ParentReceipt, ...], renewal_image_id: bytes, base_image_id: bytes):
    images = {"renewal_image_id": renewal_image_id, "base_image_id": base_image_id}
    claims = tuple(parent.claim for parent in parents)
    witness = encode_renewal_witness(policy=policy, target=target, transaction=transaction, parents=claims, **images)
    journal = renewal_claim(policy=policy, target=target, output=transaction.outputs[target.vout], **images)
    approved = predecessor_claims(policy=policy, parents=claims, **images)
    assumptions = [
        {"receipt": str(parent.path.resolve(strict=True)), "image_id": image.hex(), "journal": digest.hex()}
        for parent, (image, digest) in zip(parents, approved, strict=True)
    ]
    return witness, journal, assumptions


def _write_material(directory: Path, witness: bytes, journal: bytes, assumptions: list[dict[str, str]]) -> None:
    (directory / "witness.bin").write_bytes(witness)
    (directory / "journal.bin").write_bytes(journal)
    (directory / "assumptions.json").write_text(json.dumps(assumptions, indent=2) + "\n", encoding="utf-8")


def prove_renewed_receipt(*, transaction: Transaction, target: Outpoint, parents: tuple[ParentReceipt, ...],
                          policy: LineagePolicy, renewal_image_id: bytes, base_image_id: bytes,
                          renewal_host: Path, r0vm: Path, renewal_image: Path, destination: Path) -> dict:
    """Prove a finalized transfer with ordered predecessor receipts and publish a new receipt."""
    if os.path.lexists(destination):
        raise FileExistsError(f"renewal receipt already exists: {destination}")
    witness, journal, assumptions = _renewal_material(
        policy=policy, target=target, transaction=transaction, parents=parents,
        renewal_image_id=renewal_image_id, base_image_id=base_image_id,
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="colorroot-renewal-", dir=destination.parent) as scratch:
        private = Path(scratch)
        _write_material(private, witness, journal, assumptions)
        pending = private / "receipt.bin"
        command = [renewal_host.resolve(strict=True), "prove", r0vm.resolve(strict=True),
                   renewal_image.resolve(strict=True), private / "witness.bin", private / "journal.bin",
                   renewal_image_id.hex(), pending, private / "assumptions.json"]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode:
            raise RuntimeError(f"renewal host failed: {result.stderr.strip()}")
        report = json.loads(result.stdout)
        size = pending.stat().st_size if pending.is_file() else 0
        if (not isinstance(report, dict) or report.get("status") != "proved_and_verified"
                or report.get("image_id") != renewal_image_id.hex() or report.get("journal") != journal.hex()
                or size == 0 or size != report.get("successor_receipt_bytes")):
            raise RuntimeError("renewal host did not report a verified receipt for this transaction")
        os.link(pending, destination)
    return {**report, "private_witness_bytes": len(witness)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("profile", "transaction", "parents", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--target", type=parse_outpoint, required=True)
    parser.add_argument("--renewal-image-id", type=bytes.fromhex, required=True)
    parser.add_argument("--base-image-id", type=bytes.fromhex, required=True)
    args = parser.parse_args()
    try:
        policy = load_policy(args.profile)
        tx = Transaction.parse(args.transaction.read_bytes())
        entries = json.loads(args.parents.read_bytes())
        def output(item):
            owner, value = bytes.fromhex(item["owner_key"]), item["colored_sats"]
            if isinstance(policy, ManagedSettlementPolicy):
                return managed_token_output(policy, owner, value, frozen=item["frozen"])
            return token_output(policy, owner, value)

        parents = tuple(ParentReceipt(
            ParentReceiptClaim(item["kind"], parse_outpoint(item["outpoint"]), output(item)),
            args.parents.parent / item["receipt"],
        ) for item in entries)
        witness, journal, assumptions = _renewal_material(
            policy=policy, target=args.target, transaction=tx, parents=parents,
            renewal_image_id=args.renewal_image_id, base_image_id=args.base_image_id,
        )
        args.output.mkdir(parents=True, exist_ok=True)
        _write_material(args.output, witness, journal, assumptions)
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
