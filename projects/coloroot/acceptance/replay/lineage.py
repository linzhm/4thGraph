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

from contract import BATCH_SLOTS, BatchSettlementPolicy, open_token_lock
from lineage_inclusion import verify_lineage_inclusion
from projects.coloroot.protocol.managed import ManagedSettlementPolicy, managed_script_code, open_managed_token
from projects.coloroot.protocol.profile import Policy as LegacyPolicy
from projects.coloroot.protocol.profile import parse_outpoint, parse_policy as parse_legacy_policy
from projects.coloroot.protocol.profile import policy_script_code as legacy_script_code
from projects.coloroot.protocol.token import Token

if TYPE_CHECKING:
    from lineage_risc0 import Risc0Verifier


WITNESS_DOMAIN = b"ColorRoot/lineage-witness/v1\0"
CLAIM_DOMAIN = b"ColorRoot/confirmed-lineage/v1\0"
MAX_WITNESS_BYTES = 8 * 1024 * 1024
MAX_WITNESS_TXS = 64
MAX_TX_BYTES = 2_000_000
LineagePolicy = LegacyPolicy | ManagedSettlementPolicy
BATCH_POLICIES = (BatchSettlementPolicy, ManagedSettlementPolicy)


def load_policy(path: Path) -> LineagePolicy:
    raw = path.read_bytes()
    profile = json.loads(raw)
    if profile.get("settlement_profile_version") != 3:
        return parse_legacy_policy(raw)
    funding = profile["verifier_funding_txid"]
    slots = profile["verifier_slots"]
    if not isinstance(funding, str) or re.fullmatch(r"[0-9a-f]{64}", funding) is None:
        raise ValueError("expected the canonical CR04 verifier funding transaction ID")
    if type(slots) is not int or slots != BATCH_SLOTS:
        raise ValueError("invalid approved CR04 proof companion batch")
    policy = ManagedSettlementPolicy(
        parse_outpoint(profile["issuance_anchor"]), bytes.fromhex(profile["policy_sha256"]),
        bytes.fromhex(funding)[::-1], bytes.fromhex(profile["manager_key"]),
        bytes.fromhex(profile["companion_script_field_sha256"]),
    )
    if sha256(policy_script_code(policy)).hexdigest() != profile["token_script_code_sha256"]:
        raise ValueError("local contract build differs from the approved CR04 profile")
    return policy


def policy_script_code(policy: LineagePolicy) -> bytes:
    return managed_script_code() if isinstance(policy, ManagedSettlementPolicy) else legacy_script_code(policy)


def open_lineage_token(policy: LineagePolicy, output: Output):
    if isinstance(policy, ManagedSettlementPolicy):
        return open_managed_token(output, policy)
    return open_token_lock(policy, output)


def check_batch_companion(policy: LineagePolicy, point: Outpoint) -> None:
    if isinstance(policy, BATCH_POLICIES) and not policy.approves_verifier(point):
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
    token = open_lineage_token(policy, output)
    if token is None:
        raise ValueError("expected a canonical ColorRoot output")
    return _receipt_claim(policy, target, token, hash256(output.serialize()))


def _receipt_claim(policy: LineagePolicy, target: Outpoint, token: Token, output_hash: bytes) -> bytes:
    """Bind a token already opened against this policy to its complete TxOut hash."""
    return hash256(CLAIM_DOMAIN + token.asset_id + sha256(policy_script_code(policy)).digest() + _outpoint_wire(target)
                   + amount(token.sats) + token.owner_key + output_hash)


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
        if transfer and isinstance(policy, BATCH_POLICIES):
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


def verify_confirmed_receipt(*, raw_tx: bytes, expected: Outpoint, expected_sats: int,
                             expected_owner: bytes, policy: LineagePolicy, evidence: Mapping,
                             active_header: Callable[[int], str | None], proof: Path,
                             approved_image_id: bytes, verifier: "Risc0Verifier",
                             approved_base_image_id: bytes | None = None,
                             trusted_tip_height: int | None = None,
                             expected_frozen: bool | None = None) -> dict:
    """Verify confirmation and zk lineage using only the received transaction and proof."""
    report, _ = _verify_included_receipt(
        raw_tx=raw_tx, expected=expected, expectation=(expected_sats, expected_owner, expected_frozen),
        policy=policy, evidence=evidence, active_header=active_header, proof=proof,
        approved_image_id=approved_image_id, verifier=verifier, approved_base_image_id=approved_base_image_id,
        trusted_tip_height=trusted_tip_height,
    )
    return report


def _verify_included_receipt(*, raw_tx: bytes, expected: Outpoint, expectation: tuple[int, bytes, bool | None] | None,
                             policy: LineagePolicy, evidence: Mapping, active_header: Callable[[int], str | None],
                             proof: Path, approved_image_id: bytes, verifier: "Risc0Verifier",
                             approved_base_image_id: bytes | None = None,
                             trusted_tip_height: int | None = None,
                             expected_output_sha256: str | None = None) -> tuple[dict, Output]:
    """Verify the exact output and return it for renewal.

    An absent expectation is for a predecessor whose state is learned from
    its proof-bound TxOut at the actual input outpoint.
    """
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
    token = open_lineage_token(policy, selected)
    managed = isinstance(policy, ManagedSettlementPolicy)
    if expectation is not None:
        sats, owner, frozen = expectation
        if token is None or (token.sats, token.owner_key) != (sats, owner):
            raise ValueError("wrong received ColorRoot amount or owner")
        if managed and (type(frozen) is not bool or token.frozen != frozen):
            raise ValueError("wrong received CR04 frozen state")
        if not managed and frozen is not None:
            raise ValueError("legacy ColorRoot receipts have no managed state")
    elif token is None:
        raise ValueError("selected output is not a token under the approved ColorRoot policy")
    output_sha256 = sha256(selected.serialize()).digest()
    if expected_output_sha256 is not None and output_sha256.hex() != expected_output_sha256:
        raise ValueError("stored receipt differs from the exact accepted output")
    journal = _receipt_claim(policy, expected, token, sha256(output_sha256).digest())
    if approved_base_image_id is not None:
        from lineage_renewal import _checked_images, _renewed_claim

        journal = _renewed_claim(_checked_images(approved_image_id, approved_base_image_id), journal)
    verified = verify_receipt(verifier, proof, approved_image_id, journal)
    report = {
        "outpoint": expected.text(), "colored_sats": token.sats, "owner_key": token.owner_key.hex(),
        "issuance_anchor": policy.anchor.text(), "journal": journal.hex(),
        "zk_lineage": "verified", "image_id": verified.image_id, "proof_bytes": verified.receipt_bytes,
        "proof_verify_seconds": verified.native_verify_seconds, "inclusion": "verified", "height": height,
        **confirmation,
        "chained_receipt_recursion": "not_run" if approved_base_image_id is None else "verified",
        "spend_observation": "unknown",
    }
    if managed:
        report.update(frozen=token.frozen, output_sha256=output_sha256.hex())
    return report, selected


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
        expected_frozen=args.expected_state == "frozen" if args.expected_state is not None else None,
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
    receive.add_argument("--expected-state", choices=("active", "frozen"), help="expected CR04 managed state")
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
