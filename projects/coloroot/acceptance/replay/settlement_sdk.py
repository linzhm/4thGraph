"""Prepare and assemble a ColorRoot payment with independently supplied signatures."""

from dataclasses import dataclass

from ecdsa import BadSignatureError, SECP256k1, VerifyingKey
from ecdsa.util import sigdecode_der

from fourthgraph.bsv.script import asm, is_compressed_public_key, push, script_operations
from projects.coloroot.protocol.spend import SignRequest, UTXO, signing_request
from fourthgraph.bsv.transaction import Output, Transaction, hash256

from contract import BatchSettlementPolicy, SettlementPolicy, decode_token_script, token_signing_request, token_unlock
from payment_intent import SIGHASH, TokenState, TransferIntent, TransferPolicy, build_transfer
from prover import Build, ProofMaterial, _limbs


def settlement_transfer_policy(policy: SettlementPolicy | BatchSettlementPolicy,
                               companion: UTXO | None = None) -> TransferPolicy:
    """Adapt an approved concrete covenant to the shared transaction builder."""
    rule_id = policy.rule_id.hex()

    def open_lock(script):
        owner = decode_token_script(policy, script)
        return TokenState(policy.anchor, rule_id, owner) if owner is not None else None

    return TransferPolicy(policy.anchor, rule_id, open_lock,
                          approved_auxiliary_inputs=(companion.outpoint,) if companion is not None else ())


def _signer_der(request: SignRequest, signature: bytes) -> bytes:
    if type(signature) is not bytes:
        raise ValueError("expected a detached DER signature")
    try:
        key = VerifyingKey.from_string(request.public_key, curve=SECP256k1)
        key.verify_digest(signature, request.digest, sigdecode=sigdecode_der)
    except BadSignatureError as error:
        raise ValueError(f"invalid detached signature for {request.authorizer} vin {request.input_index}") from error
    return signature


def p2pkh_unlock(request: SignRequest, signature: bytes) -> bytes:
    """Verify and assemble a detached signature for a P2PKH signing request."""
    return push(_signer_der(request, signature) + bytes([request.sighash])) + push(request.public_key)


@dataclass(frozen=True)
class PreparedSettlement:
    intent: TransferIntent
    companion: UTXO
    holder_requests: tuple[SignRequest, ...]
    sponsor_request: SignRequest
    companion_request: SignRequest
    public_signals: tuple[str, ...]

    @property
    def tx(self) -> Transaction:
        """The immutable unsigned body shared by all signers and the prover."""
        return self.intent.tx

    def finalize(self, *, holder_signatures: tuple[bytes, ...], sponsor_signature: bytes,
                 companion_signature: bytes, proof: ProofMaterial) -> Transaction:
        """Verify signatures and assemble the prover's packet for its declared spend view."""
        if len(holder_signatures) != len(self.holder_requests):
            raise ValueError("expected one detached signature per colored input in vin order")
        request = self.companion_request
        if hash256(proof.preimage) != request.digest or proof.public_signals != self.public_signals:
            raise ValueError("proof material uses a different companion signing view or policy")
        operations = tuple(script_operations(proof.packet))
        if len(operations) != 1 or not 1 <= operations[0][0] <= 78:
            raise ValueError("expected a single nonempty companion proof push")
        opcode = proof.packet[0]
        header_bytes = 1 if opcode <= 75 else (2, 3, 5)[opcode - 76]
        if len(proof.packet) == header_bytes:
            raise ValueError("expected a single nonempty companion proof push")
        signed = self.tx
        for holder, signature in zip(self.holder_requests, holder_signatures, strict=True):
            signed = signed.with_script(holder.input_index, token_unlock(holder, _signer_der(holder, signature)))
        sponsor = self.sponsor_request
        signed = signed.with_script(sponsor.input_index, p2pkh_unlock(sponsor, sponsor_signature))
        witness = push(_signer_der(request, companion_signature) + bytes([request.sighash]))
        return signed.with_script(request.input_index, witness + push(proof.preimage) + proof.packet)


def prepare_settlement(*, policy: SettlementPolicy | BatchSettlementPolicy, token_inputs: tuple[UTXO, ...],
                       sponsor: UTXO, companion: UTXO, token_outputs: tuple[Output, ...], fee_sats: int,
                       sponsor_key: bytes, companion_key: bytes, proof_build: Build) -> PreparedSettlement:
    """Construct one payment for caller-selected colored, fee and verifier inputs."""
    if (proof_build.policy_digest != policy.rule_id or proof_build.verifier_field_hash != policy.proof_lock_hash
            or proof_build.companion_sats != 0):
        raise ValueError("proof build differs from the approved ColorRoot settlement policy")
    if not is_compressed_public_key(companion_key) or not proof_build.script_code.startswith(
        push(companion_key) + asm("OP_CHECKSIGVERIFY")
    ):
        raise ValueError("companion public key differs from the configured proof signer")
    previous = (*token_inputs, sponsor, companion)
    intent = build_transfer(previous, token_outputs, policy=settlement_transfer_policy(policy, companion),
                            fee_sats=fee_sats)
    expected_vins = tuple(range(len(token_inputs)))
    if (tuple(item.vin for item in intent.token_inputs) != expected_vins or intent.sponsor_vin != len(token_inputs)
            or intent.auxiliary_vins != (len(previous) - 1,)):
        raise ValueError("expected colored inputs followed by the sponsor and verifier")
    if companion.output != Output(0, proof_build.verifier_lock):
        raise ValueError("companion input differs from the proof build's zero-satoshi verifier output")
    holders = tuple(token_signing_request(intent.tx, vin, previous, policy) for vin in expected_vins)
    fee_request = intent.sponsor_signing_request(sponsor_key)
    proof_request = signing_request("colorroot-proof", intent.tx, len(previous) - 1, companion, "settle",
                                    companion_key, SIGHASH, proof_build.script_code)
    public_signals = _limbs(policy.rule_id + proof_request.digest)
    return PreparedSettlement(intent, companion, holders, fee_request, proof_request, public_signals)
