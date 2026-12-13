"""Build and audit an issuance body before proof and signature assembly."""

from dataclasses import dataclass

from projects.coloroot.protocol.spend import SignRequest, UTXO, build_spend, signing_request
from fourthgraph.bsv.transaction import Input, Output, Transaction

from check_policy import validate_issue_inputs, validate_units
from fee_budget import FeeBudget, plan_fee_budget
from payment_intent import (
    SIGHASH, ReceiptProfile, TokenOutput, TransferPolicy, _check_transaction_body, _is_p2pkh, _owner_lock,
    _token_state,
)


@dataclass(frozen=True)
class IssuanceIntent:
    tx: Transaction
    issuer_vin: int
    anchor: UTXO
    issuer_key: bytes
    sponsor_vin: int
    sponsor: UTXO
    token_outputs: tuple[TokenOutput, ...]
    issuer_change_vout: int | None
    sponsor_change_vout: int | None
    budget: FeeBudget
    receipt_profile: ReceiptProfile | None

    def issuer_signing_request(self) -> SignRequest:
        return signing_request("colorroot-issuance", self.tx, self.issuer_vin, self.anchor,
                               "issuer", self.issuer_key, SIGHASH, self.anchor.output.script)

    def sponsor_signing_request(self, public_key: bytes) -> SignRequest:
        script = _owner_lock(public_key)
        if self.sponsor.output.script != script:
            raise ValueError("sponsor public key does not match the actual fee input")
        return signing_request("colorroot-issuance", self.tx, self.sponsor_vin, self.sponsor,
                               "sponsor", public_key, SIGHASH, script)


def _issuance_outputs(anchor, sponsor, token_output, policy, issuer_key, fee_sats):
    if not policy.rule_id:
        raise ValueError("a locally selected rule is required")
    for name, utxo in (("issuance anchor", anchor), ("sponsor", sponsor)):
        if type(utxo.vout) is not int or not 0 <= utxo.vout < len(utxo.parent.outputs):
            raise ValueError(f"{name} output index is out of range")
    if anchor.outpoint != policy.anchor:
        raise ValueError("issuance must spend the locally pinned anchor")
    if sponsor.outpoint == anchor.outpoint:
        raise ValueError("the issuance anchor cannot also be the sponsor input")

    issuer_lock = _owner_lock(issuer_key)
    _token_state(policy, anchor.output, "issuance anchor")
    _token_state(policy, sponsor.output, "sponsor input")
    if anchor.output.script != issuer_lock or anchor.output.value <= 0:
        raise ValueError("issuance anchor must be a positive P2PKH output controlled by the issuer")
    if not _is_p2pkh(sponsor.output.script):
        raise ValueError("issuance requires a separate ordinary P2PKH sponsor input")

    state = _token_state(policy, token_output, "issuance token output at vout 0")
    if state is None or not validate_units("issue-units", (token_output.value,)):
        raise ValueError("issuance token output must hold the fixed supply of colored satoshis")

    issuer_change_sats = anchor.output.value - token_output.value
    if issuer_change_sats < 0:
        raise ValueError("issuance anchor cannot fund the fixed colored satoshi supply")
    budget = plan_fee_budget((), (token_output.value,), sponsor.output.value, fee_sats=fee_sats,
                             issuer_input_sats=anchor.output.value, issuer_change_sats=issuer_change_sats)
    issuer_change = (Output(issuer_change_sats, issuer_lock),) if issuer_change_sats else ()
    sponsor_change = (Output(budget.sponsor_change_sats, sponsor.output.script),) if budget.sponsor_change_sats else ()
    return (token_output, *issuer_change, *sponsor_change), state, budget


def build_issuance(anchor: UTXO, sponsor: UTXO, token_output: Output, *, policy: TransferPolicy,
                   issuer_key: bytes, fee_sats: int) -> IssuanceIntent:
    """Assemble a body with fixed colored supply and any issuer or sponsor change."""
    outputs, _, _ = _issuance_outputs(anchor, sponsor, token_output, policy, issuer_key, fee_sats)
    tx = build_spend((anchor, sponsor), outputs)
    return check_issuance(tx, anchor, sponsor, policy=policy, issuer_key=issuer_key, fee_sats=fee_sats)


def check_issuance(tx: Transaction, anchor: UTXO, sponsor: UTXO, *, policy: TransferPolicy,
                   issuer_key: bytes, fee_sats: int) -> IssuanceIntent:
    """Check the actual issuance body without asserting signature or proof validity."""
    _check_transaction_body(tx)
    if not tx.outputs:
        raise ValueError("issuance requires a token output at vout 0")
    outputs, state, budget = _issuance_outputs(anchor, sponsor, tx.outputs[0], policy, issuer_key, fee_sats)
    points = b"".join(txin.outpoint() for txin in tx.inputs)
    anchor_point = Input(anchor.parent.txid_wire(), anchor.vout).outpoint()
    sponsor_point = Input(sponsor.parent.txid_wire(), sponsor.vout).outpoint()
    if not validate_issue_inputs(points, anchor_point, sponsor_point):
        raise ValueError("issuance must consume the actual approved anchor at vin 0 and the distinct sponsor at vin 1")
    if tx.outputs != outputs:
        raise ValueError("issuance outputs differ from the fixed supply, issuer change and sponsor change")
    issuer_change_vout = 1 if anchor.output.value > outputs[0].value else None
    return IssuanceIntent(tx, 0, anchor, issuer_key, 1, sponsor, (TokenOutput(0, outputs[0], state),),
                          issuer_change_vout, len(outputs) - 1 if budget.sponsor_change_sats else None,
                          budget, policy.receipt_profile)
