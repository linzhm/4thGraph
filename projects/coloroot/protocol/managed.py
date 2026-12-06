"""Prepare native CR04 management spends and assemble external authorization."""

from dataclasses import dataclass, replace
from enum import StrEnum
from functools import cache
from hashlib import new, sha256

from fourthgraph.bsv.native_payments import p2pkh_lock
from fourthgraph.bsv.script import asm, is_compressed_public_key, push, script_operations
from fourthgraph.bsv.spend import SignRequest, UTXO, build_spend, signing_preimage, signing_request
from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, amount
from fourthgraph.compiler.api import BuildRequest, build
from fourthgraph.compiler.source import evaluate

from .token import BATCH_SLOTS, FORTH, SIGHASH, Token, _check_token_amount, _constructor, proof_field_hash


TAG = b"CR\x04"
IDENTITY_SIZE = 136
STATE_SIZE = 170
STATE_PREFIX = bytes((0x4c, STATE_SIZE)) + TAG
SEPARATOR = asm("OP_CODESEPARATOR")
CONSTRUCTOR = "managed-constructor.fth"


class ManagementAction(StrEnum):
    FREEZE = "freeze"
    UNFREEZE = "unfreeze"

    @property
    def wire(self) -> bytes:
        return b"\x01" if self is ManagementAction.FREEZE else b"\x02"


@dataclass(frozen=True)
class ManagedSettlementPolicy:
    """Locally installed CR04 issuance, manager, and verifier approval."""

    anchor: Outpoint
    rule_id: bytes
    verifier_funding_txid: bytes
    manager_key: bytes
    proof_lock_hash: bytes

    def __post_init__(self) -> None:
        if (not isinstance(self.anchor, Outpoint) or type(self.anchor.vout) is not int
                or not 0 <= self.anchor.vout < 2**32 or not is_compressed_public_key(self.manager_key)
                or any(type(value) is not bytes or len(value) != 32 for value in (
                    self.anchor.txid, self.rule_id, self.verifier_funding_txid, self.proof_lock_hash,
                ))):
            raise ValueError("invalid approved CR04 settlement policy")

    def identity(self) -> bytes:
        anchor = Input(self.anchor.txid, self.anchor.vout).outpoint()
        word = _constructor(CONSTRUCTOR).words["cr04-identity"]
        identity, = evaluate(word, anchor, self.rule_id, self.verifier_funding_txid, self.manager_key)
        return identity

    def approves_verifier(self, outpoint: Outpoint) -> bool:
        return (outpoint.txid == self.verifier_funding_txid and type(outpoint.vout) is int
                and 0 <= outpoint.vout < BATCH_SLOTS)


@dataclass(frozen=True)
class ManagedToken(Token):
    status: bool

    @property
    def frozen(self) -> bool:
        return self.status


@cache
def managed_script_code() -> bytes:
    """Compile the CR04 covenant and add its Forth entry prologue."""
    source = FORTH / "settlement-managed.fth"
    artifact = build(BuildRequest(source, entry="settle", options={"optimize": "safe"}))["artifact"]
    script = _constructor(CONSTRUCTOR).emit("cr04-settlement-code", bytes.fromhex(artifact["script_hex"]))
    if not 253 <= len(script) < 32_768 - STATE_SIZE - 3:
        raise ValueError("compiled CR04 script is outside the compact output profile")
    return script


def managed_token_output(policy: ManagedSettlementPolicy, holder_key: bytes, sats: int, *,
                         frozen: bool = False) -> Output:
    """Construct one exact CR04 output using the native Forth constructor."""
    _check_token_amount(sats, "token satoshis outside the approved range")
    if not is_compressed_public_key(holder_key) or type(frozen) is not bool:
        raise ValueError("expected a compressed holder key and a boolean managed state")
    script = _constructor(CONSTRUCTOR).emit("cr04-token-lock", policy.identity(), holder_key, bytes((frozen,)),
                                           managed_script_code())
    return Output(sats, script)


def open_managed_token(output: Output, policy: ManagedSettlementPolicy) -> ManagedToken | None:
    """Open the holder and state only after reconstructing the approved script."""
    if not output.script.startswith(STATE_PREFIX):
        return None
    holder_end = 2 + STATE_SIZE - 1
    holder = output.script[2 + IDENTITY_SIZE:holder_end]
    status = output.script[holder_end:holder_end + 1]
    if status not in (b"\0", b"\x01") or not is_compressed_public_key(holder):
        raise ValueError("invalid CR04 holder or managed state")
    frozen = status == b"\x01"
    if managed_token_output(policy, holder, output.value, frozen=frozen).script != output.script:
        raise ValueError("token lock differs from the approved CR04 settlement policy")
    return ManagedToken(policy.anchor, policy.rule_id, holder, output.value, policy.identity(), frozen)


def _checked_der(request: SignRequest, signature: bytes) -> bytes:
    from ecdsa import BadSignatureError, SECP256k1, VerifyingKey
    from ecdsa.util import sigdecode_der

    if type(signature) is not bytes:
        raise ValueError(f"expected a detached DER signature for {request.authorizer}")
    try:
        key = VerifyingKey.from_string(request.public_key, curve=SECP256k1)
        key.verify_digest(signature, request.digest, sigdecode=sigdecode_der)
    except BadSignatureError as error:
        raise ValueError(f"invalid detached signature for {request.authorizer} vin {request.input_index}") from error
    return signature


def _check_proof_packet(packet: bytes) -> None:
    if type(packet) is bytes:
        try:
            operations = tuple(script_operations(packet))
        except ValueError as error:
            raise ValueError("expected a single nonempty companion proof push") from error
        if len(operations) == 1 and 1 <= packet[0] <= 78:
            opcode = packet[0]
            header_bytes = 1 if opcode <= 75 else (2, 3, 5)[opcode - 76]
            if len(packet) > header_bytes:
                return
    raise ValueError("expected a single nonempty companion proof push")


def _companion_script_code(lock: bytes, public_key: bytes) -> bytes:
    # A byte inside a data push cannot select the BIP143 signing suffix.
    offset = 0
    start = None
    for operation in script_operations(lock):
        offset += len(operation)
        if operation == SEPARATOR:
            start = offset
    if start is not None and is_compressed_public_key(public_key):
        code = lock[start:]
        key_push = push(public_key)
        if code.startswith((key_push + asm("OP_CHECKSIGVERIFY"), key_push + asm("OP_CHECKSIG"))):
            return code
    raise ValueError("companion public key differs from the approved verifier signing path")


@dataclass(frozen=True)
class PreparedManagement:
    """One frozen transaction body and its detached authorizations."""

    action: ManagementAction
    tx: Transaction
    state_before: ManagedToken
    state_after: ManagedToken
    fee_sats: int
    manager_request: SignRequest
    sponsor_request: SignRequest
    companion_request: SignRequest

    @property
    def companion_preimage(self) -> bytes:
        return self.companion_request.witness_data[0]

    @property
    def public_signals(self) -> tuple[str, ...]:
        statement = self.state_before.rule_id + self.companion_request.digest
        return tuple(str(int.from_bytes(statement[i:i + 16], "big")) for i in range(0, 64, 16))

    def assemble(self, *, manager_signature: bytes, sponsor_signature: bytes, companion_signature: bytes,
                 proof_packet: bytes, proof_public_signals: tuple[str, ...] | list[str]) -> Transaction:
        """Check detached signatures and proof statement before assembling its witness."""
        if not isinstance(proof_public_signals, (tuple, list)) or tuple(proof_public_signals) != self.public_signals:
            raise ValueError("proof material uses a different companion signing view or policy")
        _check_proof_packet(proof_packet)
        manager, sponsor, companion = self.manager_request, self.sponsor_request, self.companion_request
        if any(request.transaction != self.tx for request in (manager, sponsor, companion)):
            raise ValueError("the management body differs from its signing requests")
        manager_der = _checked_der(manager, manager_signature)
        sponsor_der = _checked_der(sponsor, sponsor_signature)
        companion_der = _checked_der(companion, companion_signature)
        token_witness = _constructor(CONSTRUCTOR).emit("cr04-holder-unlock", *manager.witness_data, manager_der)
        flag = bytes((SIGHASH,))
        sponsor_witness = push(sponsor_der + flag) + push(sponsor.public_key)
        companion_witness = push(companion_der + flag) + push(self.companion_preimage) + proof_packet
        return self.tx.with_script(0, token_witness).with_script(1, sponsor_witness).with_script(2, companion_witness)


def prepare_management(*, policy: ManagedSettlementPolicy, action: ManagementAction | str, token: UTXO,
                       sponsor: UTXO, companion: UTXO, fee_sats: int, sponsor_key: bytes,
                       companion_key: bytes) -> PreparedManagement:
    """Construct freeze or unfreeze from the caller's exact resolved prevouts."""
    action = ManagementAction(action)
    previous = (token, sponsor, companion)
    for coin in previous:
        if type(coin.vout) is not int or not 0 <= coin.vout < len(coin.parent.outputs):
            raise ValueError("management previous output index is out of range")
    if len({coin.outpoint for coin in previous}) != 3:
        raise ValueError("management roles must consume distinct outpoints")

    state = open_managed_token(token.output, policy)
    if state is None:
        raise ValueError("vin 0 must spend a token under the approved CR04 policy")
    frozen = action is ManagementAction.FREEZE
    if state.frozen == frozen:
        raise ValueError(f"cannot {action} a {'frozen' if state.frozen else 'active'} token")
    if not is_compressed_public_key(sponsor_key):
        raise ValueError("expected a compressed sponsor public key")
    sponsor_script = p2pkh_lock(new("ripemd160", sha256(sponsor_key).digest()).digest())
    if sponsor.output.script != sponsor_script:
        raise ValueError("vin 1 must spend the ordinary P2PKH output of the supplied sponsor key")
    if sponsor.parent.version != 2 or not 1 <= len(sponsor.parent.inputs) <= 4 or sponsor.vout >= 4:
        raise ValueError("sponsor parent exceeds the approved covenant opening profile")
    amount(sponsor.output.value + state.sats)
    if type(fee_sats) is not int or not 0 < fee_sats <= sponsor.output.value:
        raise ValueError("ordinary sponsor must cover the positive miner fee")

    if (not policy.approves_verifier(companion.outpoint) or type(companion.output.value) is not int
            or companion.output.value != 0 or proof_field_hash(companion.output.script) != policy.proof_lock_hash):
        raise ValueError("vin 2 must spend an approved zero-satoshi verifier slot")
    proof_code = _companion_script_code(companion.output.script, companion_key)
    successor = managed_token_output(policy, state.owner_key, state.sats, frozen=frozen)
    next_state = replace(state, status=frozen)
    if open_managed_token(successor, policy) != next_state:
        raise ValueError("constructed CR04 successor differs from the requested state transition")
    change = sponsor.output.value - fee_sats
    outputs = (successor, Output(change, sponsor_script)) if change else (successor,)
    tx = build_spend(previous, outputs)
    token_code = managed_script_code()
    points = b"".join(txin.outpoint() for txin in tx.inputs)
    ordered = b"".join(output.serialize() for output in tx.outputs)
    manager_preimage = signing_preimage(tx, 0, token, token_code, SIGHASH)
    manager_witness = (points, b"", sponsor.parent.serialize(), ordered, action.wire, manager_preimage)
    step = f"coloroot-cr04-{action.value}"
    manager_request = signing_request(step, tx, 0, token, "manager", policy.manager_key, SIGHASH, token_code, manager_witness)
    sponsor_request = signing_request(step, tx, 1, sponsor, "sponsor", sponsor_key, SIGHASH, sponsor_script)
    companion_preimage = signing_preimage(tx, 2, companion, proof_code, SIGHASH)
    companion_request = signing_request(step, tx, 2, companion, "verifier", companion_key, SIGHASH, proof_code,
                                        (companion_preimage,))
    return PreparedManagement(action, tx, state, next_state, fee_sats,
                              manager_request, sponsor_request, companion_request)
