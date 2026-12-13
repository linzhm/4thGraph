"""Verify and plan CR04 receipts under locally approved proof and header pins."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from hashlib import file_digest, sha256
import json
from pathlib import Path
from re import fullmatch
from tempfile import TemporaryDirectory

from fourthgraph.bsv.script import is_compressed_public_key
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, validate_spend
from fourthgraph.bsv.transaction import Outpoint, Transaction, hash256
from shared.token_foundry import (
    AcceptedOutput, Adapter, AdapterPin, Inclusion, MissingReceiptPrerequisite, Operation,
    Phase, PrepareReceipt, ReceiptEvidence, ReuseVerifiedReceipt,
)

from lineage import MAX_TX_BYTES, MAX_WITNESS_BYTES, _verify_included_receipt, check_batch_companion
from lineage_inclusion import verify_lineage_inclusion
from lineage_renewal import BASE, RECURSIVE, ParentReceiptClaim, _checked_images, encode_renewal_witness
from lineage_risc0 import Risc0Verifier
from projects.coloroot.protocol.managed import ManagedSettlementPolicy, managed_script_code, open_managed_token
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


@dataclass(frozen=True)
class IncomingReceiptMaterial:
    """Locally resolved wire transaction and optional current inclusion data."""

    transaction_ref: str
    raw_tx: bytes
    inclusion_ref: str | None = None
    inclusion: Mapping | None = None

    def __post_init__(self):
        if self.inclusion_ref is None and self.inclusion is None:
            return
        if not isinstance(self.inclusion_ref, str) or not self.inclusion_ref.strip() or not isinstance(self.inclusion, Mapping):
            raise ValueError("current inclusion requires both a local reference and an inclusion record")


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


def _decode_packet(packet):
    if type(packet) is not bytes or not packet or len(packet) > MAX_WITNESS_BYTES:
        raise ValueError("expected a bounded raw CR04 receipt packet")
    data = json.loads(packet)
    if not isinstance(data, dict) or type(data.get("renewed")) is not bool:
        raise ValueError("expected an explicit CR04 receipt kind")
    if not isinstance(data.get("inclusion"), Mapping):
        raise ValueError("a CR04 receipt packet requires an inclusion record")
    return _packet_bytes(data["transaction"]), data["inclusion"], _packet_bytes(data["proof"]), data["renewed"]


def _check_pending_inputs(tx, lookup, *, spend_height, activation_height):
    parents, missing = {}, []
    for txid in dict.fromkeys(item.txid for item in tx.inputs):
        material = lookup(txid)
        if material is None:
            missing.append(f"local:cr04-input-parent:{txid[::-1].hex()}")
            continue
        raw, height = material
        if type(raw) is not bytes or not raw or len(raw) > MAX_TX_BYTES:
            raise ValueError("expected a bounded raw CR04 input parent")
        if hash256(raw) != txid:
            raise ValueError("CR04 input parent differs from the actual transaction outpoint")
        parents[txid] = raw.hex(), height
    if missing:
        return tuple(missing)
    report = validate_spend({
        "schema": REQUEST_SCHEMA, "transaction_hex": tx.serialize().hex(),
        "parents": [raw for raw, _ in parents.values()],
        "utxo_heights": [parents[item.txid][1] for item in tx.inputs],
        "spend_height": spend_height, "activation_height": activation_height,
    })
    if report["status"] != "accepted":
        raise ValueError(f"CR04 pending input validation {report['status']}: {report['diagnostic']}")
    return ()


def receipt_adapter(policy: ManagedSettlementPolicy, *, approved: AdapterPin, verifier: Risc0Verifier,
                    base_image_id: bytes, renewal_image_id: bytes, headers: Mapping[int, str],
                    trusted_tip_height: int, trusted_tip_hash: str,
                    expectations: Mapping[str, ManagedReceiptExpectation],
                    lookup_receipt: Callable[[AcceptedOutput], tuple[str, bytes] | None] | None = None,
                    lookup_incoming: Callable[[AcceptedOutput], IncomingReceiptMaterial | None] | None = None,
                    lookup_predecessor: Callable[[str], tuple[str, bytes] | None] | None = None,
                    lookup_input_parent: Callable[[bytes], tuple[bytes, int] | None] | None = None,
                    chronicle_activation_height: int | None = None) -> Adapter:
    """Verify regtest receipts and opt into reuse or preparation from local data.

    Preparation references list the exact incoming wire, then the inclusion
    record if available and the verified predecessor packets in actual colored
    input order. The host uses those references to execute the receipt job.
    Before inclusion, the host resolves each direct parent and its trusted
    creation height by wire-order txid. The pinned engine checks all inputs
    using those heights and the host's approved chain activation height.
    """
    active = dict(headers)
    expected = dict(expectations)
    if (type(trusted_tip_height) is not int or not 0 <= trusted_tip_height <= 0xffffffff
            or type(trusted_tip_hash) is not str or fullmatch(r"[0-9a-f]{64}", trusted_tip_hash) is None
            or active.get(trusted_tip_height) != trusted_tip_hash):
        raise ValueError("approved tip differs from the locally active header view")
    loaded = receipt_pin(policy, verifier, base_image_id=base_image_id, renewal_image_id=renewal_image_id)

    def target_expectation(outpoint):
        if type(outpoint) is not str:
            raise ValueError("expected a canonical CR04 outpoint")
        point = parse_outpoint(outpoint)
        expectation = expected.get(outpoint)
        if point.text() != outpoint or not isinstance(expectation, ManagedReceiptExpectation):
            raise ValueError("no locally approved expectation for the selected CR04 outpoint")
        return point, expectation

    def resolve_output(point, raw_tx, inclusion):
        if type(raw_tx) is not bytes or len(raw_tx) > MAX_TX_BYTES:
            raise ValueError("received transaction exceeds the CR04 proof profile")
        if inclusion is None:
            tx = Transaction.parse(raw_tx)
            if tx.txid_wire() != point.txid or not 0 <= point.vout < len(tx.outputs):
                raise ValueError("incoming transaction does not match the expected outpoint")
        else:
            tx = verify_lineage_inclusion(raw_tx, point, inclusion, active.get)
            if inclusion["height"] > trusted_tip_height:
                raise ValueError("inclusion is beyond the locally approved tip")
        output = tx.outputs[point.vout]
        token = open_managed_token(output, policy)
        if token is None:
            raise ValueError("selected output is not a token under the approved CR04 policy")
        return tx, output, ManagedReceiptExpectation(token.sats, token.owner_key, token.frozen)

    def verify_packet(point, data, *, expectation=None, expected_output_sha256=None):
        raw_tx, inclusion, proof, renewed = data
        if _verifier_digest(verifier) != approved.artifact_sha256:
            raise ValueError("CR04 checkpoint verifier differs from the approved artifact")
        required = (expectation.satoshis, expectation.owner, expectation.frozen) if expectation is not None else None
        with TemporaryDirectory(prefix="coloroot-cr04-receipt-") as directory:
            path = Path(directory) / "receipt.bin"
            path.write_bytes(proof)
            return _verify_included_receipt(
                raw_tx=raw_tx, expected=point, expectation=required, policy=policy, evidence=inclusion,
                active_header=active.get, proof=path, verifier=verifier, expected_output_sha256=expected_output_sha256,
                approved_image_id=renewal_image_id if renewed else base_image_id,
                approved_base_image_id=base_image_id if renewed else None, trusted_tip_height=trusted_tip_height,
            )

    def proof_report(outpoint, packet, *, expected_output_sha256=None):
        point, expectation = target_expectation(outpoint)
        report, _ = verify_packet(point, _decode_packet(packet), expectation=expectation,
                                  expected_output_sha256=expected_output_sha256)
        return report

    def validate(request):
        if request.get("network") != "regtest":
            raise ValueError("receipt network differs from the CR04 regtest profile")
        report = proof_report(request["outpoint"], request["packet"])
        return ReceiptEvidence(report["outpoint"], "proof", Inclusion(report["confirmation_basis"], report["confirmations"]))

    def plan(output):
        stored = lookup_receipt(output) if lookup_receipt is not None else None
        if stored is not None:
            reference, packet = stored
            proof_report(output.outpoint, packet, expected_output_sha256=output.output_sha256)
            return ReuseVerifiedReceipt(output, reference)
        if lookup_incoming is None:
            return MissingReceiptPrerequisite(output, ("local:verified-cr04-receipt",))

        point, expectation = target_expectation(output.outpoint)
        incoming = lookup_incoming(output)
        if incoming is None:
            return MissingReceiptPrerequisite(output, (f"local:cr04-incoming:{output.outpoint}",))
        if not isinstance(incoming, IncomingReceiptMaterial):
            raise ValueError("expected locally resolved CR04 incoming receipt material")
        tx, selected, actual = resolve_output(point, incoming.raw_tx, incoming.inclusion)
        if actual != expectation or sha256(selected.serialize()).hexdigest() != output.output_sha256:
            raise ValueError("incoming transaction differs from the exact accepted CR04 output")
        points = tuple(Outpoint(item.txid, item.vout) for item in tx.inputs)
        if (tx.version != 2 or tx.locktime != 0 or len(set(points)) != len(points)
                or any(not item.script or item.sequence != 0xffffffff for item in tx.inputs)):
            raise ValueError("receipt preparation requires a finalized CR04 transaction")
        if len(points) == 2 and points[0] == policy.anchor:
            return MissingReceiptPrerequisite(output, (f"local:cr04-base-receipt:{output.outpoint}",))
        if len(points) not in (3, 4) or policy.anchor in points:
            raise ValueError("incoming CR04 transaction has no recursive transfer shape")
        check_batch_companion(policy, points[-1])

        if incoming.inclusion is None:
            if lookup_input_parent is None or chronicle_activation_height is None:
                return MissingReceiptPrerequisite(output, ("local:cr04-full-input-verification",))
            missing_inputs = _check_pending_inputs(tx, lookup_input_parent, spend_height=trusted_tip_height + 1,
                                                   activation_height=chronicle_activation_height)
            if missing_inputs:
                return MissingReceiptPrerequisite(output, missing_inputs)

        predecessors = points[:-2]
        packets = tuple(lookup_predecessor(item.text()) if lookup_predecessor is not None else None
                        for item in predecessors)
        missing = tuple(f"local:verified-cr04-receipt:{item.text()}"
                        for item, value in zip(predecessors, packets, strict=True) if value is None)
        if missing:
            return MissingReceiptPrerequisite(output, missing)
        claims, references = [], [incoming.transaction_ref]
        if incoming.inclusion_ref is not None:
            references.append(incoming.inclusion_ref)
        for parent, (ref, packet) in zip(predecessors, packets, strict=True):
            data = _decode_packet(packet)
            _, parent_output = verify_packet(parent, data)
            claims.append(ParentReceiptClaim(RECURSIVE if data[3] else BASE, parent, parent_output))
            references.append(ref)
        encode_renewal_witness(policy=policy, target=point, transaction=tx, parents=tuple(claims),
                               renewal_image_id=renewal_image_id, base_image_id=base_image_id)
        return PrepareReceipt(output, tuple(references))

    handlers = {(operation, Phase.VALIDATE): validate for operation in (Operation.RECEIVE, Operation.VERIFY)}
    planner = plan if lookup_receipt is not None or lookup_incoming is not None else None
    return Adapter(approved, loaded, handlers, receipt_planner=planner)
