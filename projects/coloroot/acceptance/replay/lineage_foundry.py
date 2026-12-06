"""Verify CR04 receipts under locally approved proof and active-header pins."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from hashlib import file_digest, sha256
import json
from pathlib import Path
from re import fullmatch
from tempfile import TemporaryDirectory

from fourthgraph.bsv.script import is_compressed_public_key
from shared.token_foundry import (
    AcceptedOutput, Adapter, AdapterPin, Inclusion, MissingReceiptPrerequisite, Operation,
    Phase, ReceiptEvidence, ReuseVerifiedReceipt,
)

from lineage import MAX_WITNESS_BYTES, verify_confirmed_receipt
from lineage_renewal import _checked_images
from lineage_risc0 import Risc0Verifier
from projects.coloroot.protocol.managed import ManagedSettlementPolicy, managed_script_code
from projects.coloroot.protocol.profile import parse_outpoint


@dataclass(frozen=True)
class ManagedReceiptExpectation:
    satoshis: int
    owner: bytes
    frozen: bool

    def __post_init__(self):
        if (type(self.satoshis) is not int or self.satoshis <= 0 or type(self.frozen) is not bool
                or not is_compressed_public_key(self.owner)):
            raise ValueError("expected a positive CR04 amount, compressed holder and boolean frozen state")


def _verifier_digest(verifier: Risc0Verifier) -> str:
    with verifier.checkpoint_verify.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def receipt_pin(policy: ManagedSettlementPolicy, verifier: Risc0Verifier, *,
                base_image_id: bytes, renewal_image_id: bytes) -> AdapterPin:
    """Compute the loaded approval identity for the local CR04 verifier."""
    if not isinstance(policy, ManagedSettlementPolicy):
        raise ValueError("expected a CR04 settlement policy")
    images = _checked_images(renewal_image_id, base_image_id)
    profile = sha256(b"Coloroot/foundry-cr04-verified-receipts/v1\0" + policy.identity()
                     + policy.proof_lock_hash + sha256(managed_script_code()).digest() + images).hexdigest()
    return AdapterPin("coloroot", profile, _verifier_digest(verifier))


def encode_receipt_packet(raw_tx: bytes, inclusion: Mapping, proof: bytes, *, renewed: bool) -> bytes:
    """Transport the payment, inclusion branch and receipt as one opaque packet."""
    if type(raw_tx) is not bytes or not raw_tx or type(proof) is not bytes or not proof:
        raise ValueError("expected raw transaction and proof bytes")
    if not isinstance(inclusion, Mapping) or type(renewed) is not bool:
        raise ValueError("expected an inclusion record and explicit receipt kind")
    packet = {"transaction": raw_tx.hex(), "inclusion": dict(inclusion), "proof": proof.hex(), "renewed": renewed}
    return json.dumps(packet, sort_keys=True, separators=(",", ":")).encode()


def _packet_bytes(value):
    if type(value) is not str:
        raise ValueError("expected canonical hexadecimal packet bytes")
    raw = bytes.fromhex(value)
    if not raw or raw.hex() != value:
        raise ValueError("expected canonical hexadecimal packet bytes")
    return raw


def receipt_adapter(policy: ManagedSettlementPolicy, *, approved: AdapterPin, verifier: Risc0Verifier,
                    base_image_id: bytes, renewal_image_id: bytes, headers: Mapping[int, str],
                    trusted_tip_height: int, trusted_tip_hash: str,
                    expectations: Mapping[str, ManagedReceiptExpectation],
                    lookup_receipt: Callable[[AcceptedOutput], tuple[str, bytes] | None] | None = None) -> Adapter:
    """Expose regtest receipt verification and optional local receipt reuse."""
    active = dict(headers)
    expected = dict(expectations)
    if (type(trusted_tip_height) is not int or not 0 <= trusted_tip_height <= 0xffffffff
            or type(trusted_tip_hash) is not str or fullmatch(r"[0-9a-f]{64}", trusted_tip_hash) is None
            or active.get(trusted_tip_height) != trusted_tip_hash):
        raise ValueError("approved tip differs from the locally active header view")
    loaded = receipt_pin(policy, verifier, base_image_id=base_image_id, renewal_image_id=renewal_image_id)

    def proof_report(outpoint, packet):
        if type(outpoint) is not str:
            raise ValueError("expected a canonical CR04 outpoint")
        point = parse_outpoint(outpoint)
        expectation = expected.get(outpoint)
        if point.text() != outpoint or not isinstance(expectation, ManagedReceiptExpectation):
            raise ValueError("no locally approved expectation for the selected CR04 outpoint")
        if type(packet) is not bytes or not packet or len(packet) > MAX_WITNESS_BYTES:
            raise ValueError("expected a bounded raw CR04 receipt packet")
        data = json.loads(packet)
        if not isinstance(data, dict) or type(data.get("renewed")) is not bool:
            raise ValueError("expected an explicit CR04 receipt kind")
        proof = _packet_bytes(data["proof"])
        renewed = data["renewed"]
        if _verifier_digest(verifier) != approved.artifact_sha256:
            raise ValueError("CR04 checkpoint verifier differs from the approved artifact")
        with TemporaryDirectory(prefix="coloroot-cr04-receipt-") as directory:
            path = Path(directory) / "receipt.bin"
            path.write_bytes(proof)
            return verify_confirmed_receipt(
                raw_tx=_packet_bytes(data["transaction"]), expected=point, expected_sats=expectation.satoshis,
                expected_owner=expectation.owner, expected_frozen=expectation.frozen, policy=policy,
                evidence=data["inclusion"], active_header=active.get, proof=path, verifier=verifier,
                approved_image_id=renewal_image_id if renewed else base_image_id,
                approved_base_image_id=base_image_id if renewed else None, trusted_tip_height=trusted_tip_height,
            )

    def validate(request):
        if request.get("network") != "regtest":
            raise ValueError("receipt network differs from the CR04 regtest profile")
        report = proof_report(request["outpoint"], request["packet"])
        return ReceiptEvidence(report["outpoint"], "proof", Inclusion(report["confirmation_basis"], report["confirmations"]))

    def plan(output):
        stored = lookup_receipt(output)
        if stored is None:
            return MissingReceiptPrerequisite(output, ("local:verified-cr04-receipt",))
        reference, packet = stored
        report = proof_report(output.outpoint, packet)
        if report["output_sha256"] != output.output_sha256:
            raise ValueError("stored receipt differs from the exact accepted output")
        return ReuseVerifiedReceipt(output, reference)

    handlers = {(operation, Phase.VALIDATE): validate for operation in (Operation.RECEIVE, Operation.VERIFY)}
    return Adapter(approved, loaded, handlers, receipt_planner=plan if lookup_receipt is not None else None)
