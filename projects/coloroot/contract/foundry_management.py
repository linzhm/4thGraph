"""Register Coloroot's native CR04 management paths in the Foundry SDK."""

from hashlib import sha256

from fourthgraph.bsv.spend import UTXO
from fourthgraph.bsv.transaction import Transaction
from shared.token_foundry import Adapter, AdapterPin, Operation, Phase, ordered_signing_rows

from projects.coloroot.protocol.managed import (
    ManagedSettlementPolicy, managed_script_code, open_managed_token, prepare_management,
)
from projects.coloroot.protocol.profile import parse_outpoint


def management_pin(policy: ManagedSettlementPolicy) -> AdapterPin:
    """Identify the locally selected CR04 Script and verifier configuration."""
    artifact = sha256(managed_script_code()).digest()
    profile = sha256(b"Coloroot/foundry-managed-regtest/v1\0" + policy.identity()
                     + policy.proof_lock_hash + artifact).hexdigest()
    return AdapterPin("coloroot", profile, artifact.hex())


def _bytes(value):
    if type(value) is not str or len(value) % 2:
        raise ValueError("expected canonical hexadecimal wire bytes")
    raw = bytes.fromhex(value)
    if raw.hex() != value:
        raise ValueError("expected canonical hexadecimal wire bytes")
    return raw


def _previous(value) -> UTXO:
    parent = Transaction.parse(_bytes(value["transaction"]))
    index = value["vout"]
    if type(index) is not int or not 0 <= index < len(parent.outputs):
        raise ValueError("expected an actual previous output index")
    return UTXO(parent, index)


def _candidate(draft) -> str:
    return sha256(draft.tx.serialize()).hexdigest()


def management_adapter(policy: ManagedSettlementPolicy, *, approved: AdapterPin) -> Adapter:
    """Expose exact-state recognition and external-authorized freeze/unfreeze.

    The caller supplies the independent approval pin. Spend results describe
    assembled bytes. The caller still obtains complete-input and chain evidence.
    """

    def recognize(request):
        raw, text = request.get("transaction"), request.get("outpoint")
        if not isinstance(raw, bytes) or not raw or not isinstance(text, str):
            return {"status": "MissingContext", "detail": "expected the raw transaction and selected outpoint"}
        try:
            point = parse_outpoint(text)
            parent = Transaction.parse(raw)
            if point.text() != text:
                raise ValueError("expected a canonical display outpoint")
        except ValueError as error:
            return {"status": "InvalidRequest", "detail": str(error)}
        if point.txid != parent.txid_wire() or point.vout >= len(parent.outputs):
            return {"status": "CandidateMismatch", "detail": "raw transaction does not fund the selected outpoint"}
        try:
            view = open_managed_token(parent.outputs[point.vout], policy)
        except ValueError:
            view = None
        if view is None:
            return {"status": "NoMatch"}
        return {"status": "Match", "outpoint": point.text(), "frozen": view.frozen,
                "units": view.units, "carrier_sats": view.carrier_sats, "holder": view.holder.hex(),
                "issuance_anchor": view.anchor.text(), "rule_sha256": view.rule_id.hex()}

    def draft(action, request):
        return prepare_management(
            action=action, policy=policy, token=_previous(request["token"]),
            sponsor=_previous(request["sponsor"]), companion=_previous(request["companion"]),
            fee_sats=request["fee_sats"], sponsor_key=_bytes(request["sponsor_key"]),
            companion_key=_bytes(request["companion_key"]),
        )

    def prepare(action, request):
        payment = draft(action, request)
        signers = payment.manager_request, payment.sponsor_request, payment.companion_request
        signing = ordered_signing_rows((item.authorizer, item.public_key, item.digest, bytes((item.sighash,)))
                                       for item in signers)
        for row, item in zip(signing, signers, strict=True):
            row.update(outpoint=item.outpoint.text(), prevout=item.previous_output.serialize().hex())
        state = payment.state_after
        return {
            "status": "Prepared", "candidate": _candidate(payment), "action": payment.action.value,
            "transaction": payment.tx.serialize().hex(), "fee_sats": payment.fee_sats,
            "token_output": {"vout": 0, "wire": payment.tx.outputs[0].serialize().hex(),
                             "holder": state.holder.hex(), "sats": state.sats, "frozen": state.frozen},
            "signing": signing,
            "proving": {"vin": payment.companion_request.input_index, "preimage": payment.companion_preimage.hex(),
                        "ordered_prevouts": "".join(item.outpoint().hex() for item in payment.tx.inputs),
                        "public_signals": list(payment.public_signals)},
        }

    def assemble(action, request):
        payment = draft(action, request)
        if request["candidate"] != _candidate(payment):
            raise ValueError("candidate changed after preparing the management spend")
        signatures = request["signatures"]
        if signatures.keys() != {"manager", "sponsor", "verifier"}:
            raise ValueError("expected detached manager, sponsor and verifier signatures")
        proof = request["proof"]
        if _bytes(proof["preimage"]) != payment.companion_preimage:
            raise ValueError("proof preimage differs from the prepared transaction")
        signed = payment.assemble(
            manager_signature=_bytes(signatures["manager"]), sponsor_signature=_bytes(signatures["sponsor"]),
            companion_signature=_bytes(signatures["verifier"]), proof_packet=_bytes(proof["packet"]),
            proof_public_signals=tuple(proof["public_signals"]),
        )
        return {"status": "Assembled", "transaction": signed.serialize().hex(),
                "outpoint": f"{signed.txid()}:0", "candidate": request["candidate"]}

    return Adapter(approved, management_pin(policy), {
        (Operation.RECOGNIZE, Phase.VALIDATE): recognize,
        (Operation.FREEZE, Phase.PREPARE): lambda request: prepare("freeze", request),
        (Operation.FREEZE, Phase.ASSEMBLE): lambda request: assemble("freeze", request),
        (Operation.UNFREEZE, Phase.PREPARE): lambda request: prepare("unfreeze", request),
        (Operation.UNFREEZE, Phase.ASSEMBLE): lambda request: assemble("unfreeze", request),
    })
