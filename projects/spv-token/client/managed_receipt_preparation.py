"""Prepare inputs for the existing local managed-lineage CLI at wallet acceptance."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from lifecycle import integer, wire
from proof_lineage import MANAGED_STATE, MAX_UINT32, parse_outpoint, token_state
from receipt_preparation import ReceiptPreparation, ReceiptTarget
from recursive_receipt import APPROVAL_SCHEMA, MAX_PROOF_BYTES, digest
from shared.script import push
from shared.transaction import Transaction, hash256, preimage_all
from wallet_store import canonical, stored_receipt


class MissingManagedPredecessor(ValueError):
    def __init__(self, outpoint):
        self.outpoint = outpoint
        super().__init__(f"missing managed predecessor receipt for {outpoint}")


@dataclass(frozen=True)
class ManagedRenewal:
    """Prepared files for payment-binding renew-lineage, pending proof and verification."""

    transaction: bytes
    guest_policy_json: str
    expectation_json: str
    predecessor_receipt: bytes

    def stage(self, directory: Path, *, prover: Path, guest: Path):
        """Write the CLI inputs in a new private workspace and return its argv."""
        directory = directory.resolve()
        directory.mkdir(mode=0o700)
        policy = directory / "policy.json"
        received = directory / "received.wire"
        prior = directory / "predecessor.receipt"
        expected = directory / "expect.json"
        policy.write_text(self.guest_policy_json, encoding="utf-8")
        received.write_bytes(self.transaction)
        prior.write_bytes(self.predecessor_receipt)
        expected.write_text(self.expectation_json, encoding="utf-8")
        return (prover.resolve(), "renew-lineage", guest.resolve(), policy, received, prior, expected,
                directory / "received.receipt")


def managed_receipt_preparation(executor, *, approval, guest_policy, predecessor):
    """Adapt wallet acceptance to the local renew-lineage input format.

    The host supplies the approved guest policy and resolves the transaction's
    actual parent outpoint to (receipt bytes, transfer count) or None. The
    callable prepares a command; the host owns execution and receipt verification.
    """
    if approval["schema"] != APPROVAL_SCHEMA or "merge_image_id" in approval:
        raise ValueError("managed preparation requires a single-right lineage approval")
    deployment = wire(approval["deployment_sha256"], 32).hex()
    policy_hash = wire(approval["lineage_policy_sha256"], 32)
    script_code = bytes(guest_policy["verifier_script_code"])
    satoshis = integer(guest_policy["verifier_satoshis"], minimum=1)
    anchor = guest_policy["anchor"]
    guest_anchor = bytes(anchor["txid_wire"]) + integer(anchor["vout"], maximum=MAX_UINT32).to_bytes(4, "little")
    profile, right, mint, code, verifier = (
        bytes(guest_policy[field]) for field in (
            "profile_sha256", "right_output_sha256", "mint_output_sha256",
            "token_code_sha256", "verifier_lock_sha256",
        )
    )
    if any(len(value) != 32 for value in (profile, right, mint, code, verifier)) or len(guest_anchor) != 36:
        raise ValueError("invalid managed-lineage guest policy")
    if sha256(b"4thGraph/demo70/lineage-policy/v1\0" + profile + guest_anchor + right + mint + code + verifier
              + satoshis.to_bytes(8, "little") + sha256(script_code).digest()).digest() != policy_hash:
        raise ValueError("managed guest policy differs from the local approval")
    policy_json = canonical(guest_policy)
    transfer_prefix = push(profile) + bytes([34])

    def prepare(target: ReceiptTarget):
        record, _ = stored_receipt(target.wallet, target.outpoint)
        policy = record["policy"]
        anchor_txid, anchor_vout = parse_outpoint(policy["anchor"])
        if (target.deployment_sha256 != deployment or digest(policy) != deployment
                or policy["network"] != "regtest" or policy["state_encoding"] != MANAGED_STATE
                or policy.get("issuance_right_count", 1) != 1 or policy["profile"]["approval"] != "test-only"
                or anchor_txid + anchor_vout.to_bytes(4, "little") != guest_anchor
                or wire(policy["profile_sha256"], 32) != profile
                or wire(policy["token_code_sha256"], 32) != code
                or wire(policy["verifier_lock_sha256"], 32) != verifier):
            raise ValueError("accepted output is outside the approved managed regtest deployment")
        raw = wire(record["requests"][-1]["transaction_hex"])
        tx = Transaction.parse(raw)
        txid, vout = parse_outpoint(target.outpoint)
        if tx.txid_wire() != txid or vout >= len(tx.outputs):
            raise ValueError("stored wire differs from the accepted outpoint")
        output = tx.outputs[vout]
        output_hash = sha256(output.serialize()).digest()
        if output_hash.hex() != target.output_sha256:
            raise ValueError("stored output differs from the accepted output digest")
        if len(tx.inputs) != 2:
            raise ValueError("managed renewal preparation requires one token input and one verifier input")
        state = token_state(output, code, managed=True)
        parent = tx.inputs[0]
        # The managed guest parses three direct pushes: authorization, policy, action.
        signature_end = 1 + parent.script[0] if parent.script else 0
        if (not 2 <= signature_end <= 76 or not parent.script.startswith(transfer_prefix, signature_end)
                or len(parent.script) < signature_end + len(transfer_prefix) + 34):
            raise ValueError("managed receipt preparation supports ordinary transfer only")
        parent_outpoint = f"{parent.txid[::-1].hex()}:{parent.vout}"
        assumption = predecessor(parent_outpoint)
        if assumption is None:
            raise MissingManagedPredecessor(parent_outpoint)
        proof, previous_count = assumption
        if not isinstance(proof, bytes) or not 0 < len(proof) <= MAX_PROOF_BYTES:
            raise ValueError("invalid managed predecessor receipt bytes")
        # The existing CLI independently checks the assumption and generated journal.
        expected = {
            "policy_sha256": list(policy_hash),
            "coin": {"outpoint": {"txid_wire": list(txid), "vout": vout}, "output_sha256": list(output_hash),
                     "owner": list(bytes.fromhex(state["owner"])), "units": state["units"], "frozen": state["frozen"],
                     "satoshis": output.value},
            "transfer_count": integer(previous_count, maximum=MAX_UINT32 - 1) + 1,
            "token_input": {"txid_wire": list(parent.txid), "vout": parent.vout},
            "verifier_forkid_all": list(hash256(preimage_all(tx, 1, satoshis, script_code))),
        }
        return ManagedRenewal(raw, policy_json, canonical(expected), proof)

    return ReceiptPreparation(executor, prepare, approval_sha256=digest(approval))
