"""Register Coloroot's native CR04 paths in the Foundry SDK."""

from collections.abc import Mapping
from hashlib import sha256

from projects.coloroot.protocol.spend import UTXO
from fourthgraph.bsv.transaction import Transaction
from shared.token_foundry import Adapter, AdapterPin, Operation, Phase, ordered_signing_rows

from projects.coloroot.protocol.managed import (
    ManagedSettlementPolicy, managed_script_code, managed_token_output, open_managed_token,
    prepare_issuance, prepare_management, prepare_transfer,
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
    """Expose exact-state recognition and external-authorized CR04 operations.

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
        ordinary = {"policy": policy, "sponsor": _previous(request["sponsor"]),
                    "fee_sats": request["fee_sats"], "sponsor_key": _bytes(request["sponsor_key"])}
        if action == "issue":
            return prepare_issuance(anchor=_previous(request["anchor"]), issuer_key=_bytes(request["issuer_key"]),
                                    holder_key=_bytes(request["holder_key"]), **ordinary)
        settlement = {**ordinary, "companion": _previous(request["companion"]),
                      "companion_key": _bytes(request["companion_key"])}
        if action == "transfer":
            inputs, outputs = request["token_inputs"], request["token_outputs"]
            if not isinstance(inputs, (list, tuple)) or not isinstance(outputs, (list, tuple)):
                raise ValueError("expected ordered token inputs and outputs")
            return prepare_transfer(
                token_inputs=tuple(_previous(item) for item in inputs),
                token_outputs=tuple(managed_token_output(policy, _bytes(item["holder_key"]), item["sats"])
                                    for item in outputs), **settlement,
            )
        return prepare_management(action=action, token=_previous(request["token"]), **settlement)

    def signers_for(action, payment):
        if action == "issue":
            return payment.issuer_request, payment.sponsor_request
        tokens = payment.holder_requests if action == "transfer" else (payment.manager_request,)
        return (*tokens, payment.sponsor_request, payment.companion_request)

    def prepare(action, request):
        payment = draft(action, request)
        signers = signers_for(action, payment)
        signing = ordered_signing_rows((item.authorizer, item.public_key, item.digest, bytes((item.sighash,)))
                                       for item in signers)
        for row, item in zip(signing, signers, strict=True):
            row.update(outpoint=item.outpoint.text(), prevout=item.previous_output.serialize().hex())
        ordinary = action in ("issue", "transfer")
        states = payment.token_outputs if ordinary else (payment.state_after,)
        outputs = [{"vout": vout, "wire": payment.tx.outputs[vout].serialize().hex(),
                    "holder": state.holder.hex(), "sats": state.sats, "frozen": state.frozen}
                   for vout, state in enumerate(states)]
        result = {
            "status": "Prepared", "candidate": _candidate(payment), "action": action,
            "transaction": payment.tx.serialize().hex(), "fee_sats": payment.fee_sats,
            "signing": signing,
        }
        if ordinary:
            result["token_outputs"] = outputs
        else:
            result["token_output"] = outputs[0]
        if action != "issue":
            result["proving"] = {"vin": payment.companion_request.input_index, "preimage": payment.companion_preimage.hex(),
                                 "ordered_prevouts": "".join(item.outpoint().hex() for item in payment.tx.inputs),
                                 "public_signals": list(payment.public_signals)}
        return result

    def assemble(action, request):
        payment = draft(action, request)
        if request["candidate"] != _candidate(payment):
            raise ValueError("candidate changed after preparing the CR04 transaction")
        signatures = request["signatures"]
        if not isinstance(signatures, Mapping) or signatures.keys() != {item.authorizer for item in signers_for(action, payment)}:
            raise ValueError("expected detached signatures for exactly the prepared input roles")
        sponsor = _bytes(signatures["sponsor"])
        if action == "issue":
            if "proof" in request:
                raise ValueError("CR04 issuance has no companion proof input")
            signed = payment.assemble(issuer_signature=_bytes(signatures["issuer"]), sponsor_signature=sponsor)
        else:
            proof = request["proof"]
            if _bytes(proof["preimage"]) != payment.companion_preimage:
                raise ValueError("proof preimage differs from the prepared transaction")
            evidence = {"sponsor_signature": sponsor, "companion_signature": _bytes(signatures["verifier"]),
                        "proof_packet": _bytes(proof["packet"]), "proof_public_signals": proof["public_signals"]}
            if action == "transfer":
                signed = payment.assemble(holder_signatures=tuple(_bytes(signatures[row.authorizer])
                                                                  for row in payment.holder_requests), **evidence)
            else:
                signed = payment.assemble(manager_signature=_bytes(signatures["manager"]), **evidence)
        txid = signed.txid()
        result = {"status": "Assembled", "transaction": signed.serialize().hex(),
                  "outpoint": f"{txid}:0", "candidate": request["candidate"]}
        if action in ("issue", "transfer"):
            result["outpoints"] = [f"{txid}:{index}" for index in range(len(payment.token_outputs))]
        return result

    return Adapter(approved, management_pin(policy), {
        (Operation.RECOGNIZE, Phase.VALIDATE): recognize,
        (Operation.ISSUE, Phase.PREPARE): lambda request: prepare("issue", request),
        (Operation.ISSUE, Phase.ASSEMBLE): lambda request: assemble("issue", request),
        (Operation.TRANSFER, Phase.PREPARE): lambda request: prepare("transfer", request),
        (Operation.TRANSFER, Phase.ASSEMBLE): lambda request: assemble("transfer", request),
        (Operation.FREEZE, Phase.PREPARE): lambda request: prepare("freeze", request),
        (Operation.FREEZE, Phase.ASSEMBLE): lambda request: assemble("freeze", request),
        (Operation.UNFREEZE, Phase.PREPARE): lambda request: prepare("unfreeze", request),
        (Operation.UNFREEZE, Phase.ASSEMBLE): lambda request: assemble("unfreeze", request),
    })
