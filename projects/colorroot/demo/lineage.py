"""Prepare ColorRoot's bounded zk lineage witness and verify an exact receipt."""

import argparse
from collections.abc import Callable, Iterable, Mapping
from hashlib import sha256
import json
import lzma
from pathlib import Path
import re
from typing import TYPE_CHECKING

from fourthgraph.bsv.transaction import Outpoint, Output, Transaction, amount, hash256

from contract import BATCH_SLOTS, BatchSettlementPolicy, SettlementPolicy, open_token_lock, script_code
from lineage_inclusion import verify_lineage_inclusion
from settlement_receipt import parse_outpoint

if TYPE_CHECKING:
    from lineage_risc0 import Risc0Verifier


WITNESS_DOMAIN = b"ColorRoot/lineage-witness/v1\0"
CLAIM_DOMAIN = b"ColorRoot/confirmed-lineage/v1\0"
MAX_WITNESS_BYTES = 8 * 1024 * 1024
MAX_WITNESS_TXS = 64
MAX_TX_BYTES = 2_000_000
LineagePolicy = SettlementPolicy | BatchSettlementPolicy


def policy_script_code(policy: LineagePolicy) -> bytes:
    return script_code(batched=True) if isinstance(policy, BatchSettlementPolicy) else script_code()


def check_batch_companion(policy: LineagePolicy, point: Outpoint) -> None:
    if isinstance(policy, BatchSettlementPolicy) and not policy.approves_verifier(point):
        raise ValueError("incorrect proof companion batch slot")


def _outpoint_wire(point: Outpoint) -> bytes:
    if (type(point.txid) is not bytes or len(point.txid) != 32
            or type(point.vout) is not int or not 0 <= point.vout < 2**32):
        raise ValueError("invalid lineage outpoint")
    return point.txid + point.vout.to_bytes(4, "little")


def _field(raw: bytes) -> bytes:
    return len(raw).to_bytes(4, "little") + raw


def encode_witness(*, policy: LineagePolicy, target: Outpoint,
                   transactions: Iterable[Transaction]) -> bytes:
    """Serialize bounded private transaction data for the SPV Token zkVM runner."""
    frame = bytearray(WITNESS_DOMAIN + policy.identity() + _outpoint_wire(target) + _field(policy_script_code(policy)))
    count_offset = len(frame)
    frame.extend(bytes(4))
    count = 0
    for tx in transactions:
        count += 1
        raw = tx.serialize()
        if count > MAX_WITNESS_TXS or len(raw) > MAX_TX_BYTES or len(frame) + len(raw) + 4 > MAX_WITNESS_BYTES:
            raise ValueError("private transaction data exceeds the ColorRoot proof profile")
        frame.extend(_field(raw))
    if count == 0:
        raise ValueError("private transaction data is empty")
    frame[count_offset:count_offset + 4] = count.to_bytes(4, "little")
    return _field(frame)


def receipt_claim(policy: LineagePolicy, target: Outpoint, output: Output) -> bytes:
    """The verifier independently derives the expected 32-byte journal."""
    token = open_token_lock(policy, output)
    if token is None:
        raise ValueError("expected a canonical ColorRoot output")
    return hash256(CLAIM_DOMAIN + policy.identity() + sha256(policy_script_code(policy)).digest() + _outpoint_wire(target)
                   + amount(token.sats) + token.owner_key + hash256(output.serialize()))


def select_witness_transactions(policy: LineagePolicy, target: Outpoint,
                                transactions: Mapping[bytes, Transaction]) -> tuple[Transaction, ...]:
    """Select data from the sender's store. The guest validates its wire and roles."""
    selected = {}
    processed = set()
    pending = [target.txid]
    anchor = _outpoint_wire(policy.anchor)
    while pending:
        txid = pending.pop()
        if txid in processed:
            continue
        tx = transactions.get(txid)
        if tx is None:
            raise ValueError(f"sender is missing ancestor transaction {txid[::-1].hex()}")
        processed.add(txid)
        selected[txid] = tx
        transfer = not tx.inputs or tx.inputs[0].outpoint() != anchor
        if transfer and len(tx.inputs) not in (3, 4):
            raise ValueError("transaction has no authorized issuance anchor or valid transfer shape")
        parents = tx.inputs
        if transfer and isinstance(policy, BatchSettlementPolicy):
            companion = tx.inputs[-1]
            check_batch_companion(policy, Outpoint(companion.txid, companion.vout))
            parents = tx.inputs[:-1]
        for txin in parents:
            previous = transactions.get(txin.txid)
            if previous is None:
                raise ValueError(f"sender is missing previous transaction {txin.txid[::-1].hex()}")
            selected[txin.txid] = previous
        if transfer:
            pending.extend(txin.txid for txin in tx.inputs[:-2])
    return tuple(selected.values())


def load_policy(path: Path) -> LineagePolicy:
    profile = json.loads(path.read_bytes())
    anchor = parse_outpoint(profile["issuance_anchor"])
    rule_id = bytes.fromhex(profile["policy_sha256"])
    lock_hash = bytes.fromhex(profile["companion_script_field_sha256"])
    if "verifier_funding_txid" in profile or "verifier_slots" in profile:
        funding_txid = profile["verifier_funding_txid"]
        slots = profile["verifier_slots"]
        if type(funding_txid) is not str or len(funding_txid) != 64 or type(slots) is not int or slots != BATCH_SLOTS:
            raise ValueError("invalid approved ColorRoot proof companion batch")
        policy = BatchSettlementPolicy(anchor, rule_id, bytes.fromhex(funding_txid)[::-1], lock_hash)
    else:
        policy = SettlementPolicy(anchor, rule_id, lock_hash)
    policy.identity()
    if sha256(policy_script_code(policy)).hexdigest() != profile["token_script_code_sha256"]:
        raise ValueError("local contract build differs from the approved ColorRoot profile")
    return policy


def verify_confirmed_receipt(*, raw_tx: bytes, expected: Outpoint, expected_sats: int,
                             expected_owner: bytes, policy: LineagePolicy, evidence: Mapping,
                             active_header: Callable[[int], str | None], proof: Path,
                             approved_image_id: bytes, verifier: "Risc0Verifier",
                             approved_base_image_id: bytes | None = None,
                             trusted_tip_height: int | None = None) -> dict:
    """Verify confirmation and zk lineage using only the received transaction and proof."""
    from lineage_risc0 import verify_receipt

    if type(raw_tx) is not bytes or len(raw_tx) > MAX_TX_BYTES:
        raise ValueError("received transaction exceeds the ColorRoot proof profile")
    tx = verify_lineage_inclusion(raw_tx, expected, evidence, active_header)
    height = evidence["height"]
    confirmation = {"confirmations": 1, "confirmation_basis": "verified_inclusion_lower_bound"}
    if trusted_tip_height is not None:
        if type(trusted_tip_height) is not int or not height <= trusted_tip_height <= 0xffffffff:
            raise ValueError("trusted tip height must be at or after the inclusion height")
        tip_hash = active_header(trusted_tip_height)
        if not isinstance(tip_hash, str) or re.fullmatch(r"[0-9a-f]{64}", tip_hash) is None:
            raise ValueError("trusted tip height is not in the locally trusted active chain")
        confirmation.update(confirmations=trusted_tip_height - height + 1, confirmation_basis="local_active_tip",
                            trusted_tip={"height": trusted_tip_height, "block_hash": tip_hash})
    selected = tx.outputs[expected.vout]
    token = open_token_lock(policy, selected)
    if token is None or (token.sats, token.owner_key) != (expected_sats, expected_owner):
        raise ValueError("wrong received ColorRoot amount or owner")
    if approved_base_image_id is None:
        journal = receipt_claim(policy, expected, selected)
    else:
        from lineage_renewal import renewal_claim

        journal = renewal_claim(policy=policy, target=expected, output=selected,
                                renewal_image_id=approved_image_id, base_image_id=approved_base_image_id)
    verified = verify_receipt(verifier, proof, approved_image_id, journal)
    return {
        "outpoint": expected.text(), "colored_sats": token.sats, "owner_key": token.owner_key.hex(),
        "issuance_anchor": policy.anchor.text(), "journal": journal.hex(),
        "zk_lineage": "verified", "image_id": verified.image_id, "proof_bytes": verified.receipt_bytes,
        "proof_verify_seconds": verified.native_verify_seconds, "inclusion": "verified", "height": height,
        **confirmation,
        "chained_receipt_recursion": "not_run" if approved_base_image_id is None else "verified",
        "spend_observation": "unknown",
    }


def _prepare(args):
    if args.transactions.suffix == ".xz":
        with lzma.open(args.transactions, "rt", encoding="utf-8") as raw:
            archive = json.load(raw)
    else:
        archive = json.loads(args.transactions.read_bytes())
    transactions = {bytes.fromhex(txid)[::-1]: Transaction.parse(bytes.fromhex(raw)) for txid, raw in archive.items()}
    policy = load_policy(args.profile)
    selected = select_witness_transactions(policy, args.target, transactions)
    if args.target.vout >= len(selected[0].outputs):
        raise ValueError("target output index is out of range")
    output = selected[0].outputs[args.target.vout]
    journal = receipt_claim(policy, args.target, output)
    witness = encode_witness(policy=policy, target=args.target, transactions=selected)
    args.witness.write_bytes(witness)
    args.journal.write_bytes(journal)


def _receive(args):
    from lineage_risc0 import Risc0Verifier

    headers = json.loads(args.active_headers.read_bytes())
    if not isinstance(headers, dict):
        raise ValueError("expected a local height-to-block-hash mapping")
    result = verify_confirmed_receipt(
        raw_tx=args.transaction.read_bytes(), expected=args.target, expected_sats=args.expected_sats,
        expected_owner=args.expected_owner, policy=load_policy(args.profile),
        evidence=json.loads(args.inclusion.read_bytes()), active_header=lambda height: headers.get(str(height)),
        proof=args.proof, approved_image_id=args.approved_image_id,
        verifier=Risc0Verifier(checkpoint_verify=args.checkpoint_verify.resolve()),
        approved_base_image_id=args.approved_base_image_id, trusted_tip_height=args.trusted_tip_height,
    )
    print(json.dumps(result, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    prepare = commands.add_parser("prepare", help="prepare the sender's private witness")
    prepare.set_defaults(run=_prepare)
    for name in ("transactions", "witness", "journal"):
        prepare.add_argument("--" + name, type=Path, required=True)
    receive = commands.add_parser("verify", help="verify a proof for an exact confirmed output")
    receive.set_defaults(run=_receive)
    for name in ("transaction", "inclusion", "proof", "checkpoint-verify"):
        receive.add_argument("--" + name, type=Path, required=True)
    receive.add_argument("--active-headers", type=Path, required=True, help="local height-to-block-hash mapping")
    receive.add_argument("--trusted-tip-height", type=int, help="trusted tip height present in the local active headers")
    receive.add_argument("--expected-sats", type=int, required=True)
    receive.add_argument("--expected-owner", type=bytes.fromhex, required=True)
    receive.add_argument("--approved-image-id", type=bytes.fromhex, required=True)
    receive.add_argument("--approved-base-image-id", type=bytes.fromhex, help="base image ID for a renewed receipt")
    for command in (prepare, receive):
        command.add_argument("--profile", type=Path, required=True, help="locally approved settlement profile")
        command.add_argument("--target", type=parse_outpoint, required=True)
    args = parser.parse_args()
    try:
        args.run(args)
    except (KeyError, OSError, RuntimeError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
