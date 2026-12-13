"""Identify and assemble local inputs for the existing managed-lineage guest."""

from dataclasses import dataclass
from hashlib import sha256
import json

from lifecycle import integer, wire
from proof_lineage import MANAGED_STATE, MAX_UINT32, POLICY_SCHEMA, parse_outpoint, token_state
from receipt_preparation import ReceiptTarget
from recursive_receipt import APPROVAL_SCHEMA, MAX_PROOF_BYTES, digest
from shared.script import push
from shared.transaction import Transaction, hash256, preimage_all
from wallet_store import canonical


POLICY_DOMAIN = b"4thGraph/demo70/lineage-policy/v1\0"


@dataclass(frozen=True)
class ManagedRenewalMaterial:
    image_id: str
    verifier_sha256: str
    guest_policy_json: str
    transaction: bytes
    predecessor_receipt: bytes
    expectation_json: str


@dataclass(frozen=True)
class ManagedRenewalTarget:
    image_id: str
    verifier_sha256: str
    guest_policy_json: str
    transaction: bytes
    predecessor_outpoint: str
    _expectation_json: str

    def with_predecessor(self, outpoint, receipt, transfer_count) -> ManagedRenewalMaterial:
        """Bind host-supplied material to the identified input for later verification."""
        if outpoint != self.predecessor_outpoint:
            raise ValueError("predecessor material refers to a different token input")
        if not isinstance(receipt, bytes) or not 0 < len(receipt) <= MAX_PROOF_BYTES:
            raise ValueError("invalid managed predecessor receipt bytes")
        expected = json.loads(self._expectation_json)
        expected["transfer_count"] = integer(transfer_count, maximum=MAX_UINT32 - 1) + 1
        return ManagedRenewalMaterial(
            self.image_id, self.verifier_sha256, self.guest_policy_json, self.transaction, receipt, canonical(expected),
        )


def guest_bytes(value, length=None):
    if not isinstance(value, list) or any(type(item) is not int or not 0 <= item <= 255 for item in value):
        raise ValueError("expected a byte array in the managed guest policy")
    if length is not None and len(value) != length:
        raise ValueError("managed guest policy byte array has an unexpected length")
    return bytes(value)


def identify_managed_renewal(target: ReceiptTarget, record, *, approval, guest_policy) -> ManagedRenewalTarget:
    """Project one exact wallet-accepted managed transfer into the guest's input format."""
    policy = record["policy"]
    if (approval.get("schema") != APPROVAL_SCHEMA or "merge_image_id" in approval
            or policy.get("schema") != POLICY_SCHEMA or policy.get("network") != "regtest"
            or policy.get("state_encoding") != MANAGED_STATE or policy.get("issuance_right_count", 1) != 1
            or policy.get("profile", {}).get("approval") != "test-only"):
        raise ValueError("expected an approved single-right managed regtest deployment")

    deployment = wire(approval["deployment_sha256"], 32).hex()
    profile = wire(policy["profile_sha256"], 32)
    if target.deployment_sha256 != deployment or digest(policy) != deployment or digest(policy["profile"]) != profile.hex():
        raise ValueError("accepted output is outside the approved managed deployment")

    image_id = wire(approval["image_id"], 32).hex()
    verifier_sha256 = wire(approval["verifier_sha256"], 32).hex()
    policy_hash = wire(approval["lineage_policy_sha256"], 32)
    script_code = guest_bytes(guest_policy["verifier_script_code"])
    satoshis = integer(guest_policy["verifier_satoshis"], minimum=1)
    anchor = guest_policy["anchor"]
    guest_anchor = guest_bytes(anchor["txid_wire"], 32) + integer(anchor["vout"], maximum=MAX_UINT32).to_bytes(4, "little")
    guest_profile, right, mint, code, verifier = (
        guest_bytes(guest_policy[field], 32) for field in (
            "profile_sha256", "right_output_sha256", "mint_output_sha256",
            "token_code_sha256", "verifier_lock_sha256",
        )
    )
    anchor_txid, anchor_vout = parse_outpoint(policy["anchor"])
    if (guest_profile != profile or guest_anchor != anchor_txid + anchor_vout.to_bytes(4, "little")
            or code != wire(policy["token_code_sha256"], 32) or verifier != wire(policy["verifier_lock_sha256"], 32)
            or sha256(POLICY_DOMAIN + profile + guest_anchor + right + mint + code + verifier
                      + satoshis.to_bytes(8, "little") + sha256(script_code).digest()).digest() != policy_hash):
        raise ValueError("managed guest policy differs from the local approval")

    requests = record.get("requests")
    if not requests:
        raise ValueError("missing committed transaction wire for the accepted output")
    raw = wire(requests[-1]["transaction_hex"])
    tx = Transaction.parse(raw)
    txid, vout = parse_outpoint(target.outpoint)
    if tx.txid_wire() != txid or vout >= len(tx.outputs):
        raise ValueError("stored wire differs from the accepted outpoint")
    output = tx.outputs[vout]
    output_hash = sha256(output.serialize()).digest()
    if output_hash.hex() != target.output_sha256:
        raise ValueError("stored output differs from the accepted output digest")
    if len(tx.inputs) != 2 or len(tx.outputs) not in (1, 2) or tx.inputs[0].outpoint() == tx.inputs[1].outpoint():
        raise ValueError("managed receipt preparation requires a single token input and its verifier input")

    paid = token_state(tx.outputs[0], code, managed=True)
    state = token_state(output, code, managed=True)
    parent = tx.inputs[0]
    authorization_end = 1 + parent.script[0] if parent.script else 0
    action = bytes.fromhex(paid["owner"]) + bytes([paid["units"]])
    prefix = push(profile) + push(action)
    if (state["frozen"] or paid["frozen"] or not 2 <= authorization_end <= 76
            or not parent.script.startswith(prefix, authorization_end)):
        raise ValueError("managed receipt preparation supports ordinary transfer only")

    expected = {
        "policy_sha256": list(policy_hash),
        "coin": {"outpoint": {"txid_wire": list(txid), "vout": vout}, "output_sha256": list(output_hash),
                 "owner": list(bytes.fromhex(state["owner"])), "units": state["units"], "frozen": state["frozen"],
                 "satoshis": output.value},
        "token_input": {"txid_wire": list(parent.txid), "vout": parent.vout},
        "verifier_forkid_all": list(hash256(preimage_all(tx, 1, satoshis, script_code))),
    }
    return ManagedRenewalTarget(
        image_id, verifier_sha256, canonical(guest_policy), raw, f"{parent.txid[::-1].hex()}:{parent.vout}",
        canonical(expected),
    )
