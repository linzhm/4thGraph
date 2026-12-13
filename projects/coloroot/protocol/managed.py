"""Prepare native CR04 lifecycle transactions and assemble external authorization."""

from dataclasses import dataclass, replace
from enum import StrEnum
from functools import cache
from hashlib import new, sha256

from fourthgraph.bsv.native_payments import p2pkh_lock
from fourthgraph.bsv.script import asm, is_compressed_public_key, push, script_operations
from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, amount
from fourthgraph.compiler.source import evaluate

from .forth import compile_settlement
from .spend import SignRequest, UTXO, build_spend, signing_preimage, signing_request
from .token import BATCH_SLOTS, FORTH, SIGHASH, SUPPLY, Token, _check_token_amount, _constructor, proof_field_hash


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
    script = _constructor(CONSTRUCTOR).emit("cr04-settlement-code", compile_settlement(source))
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
    from ecdsa.der import UnexpectedDER
    from ecdsa.util import sigdecode_der

    if type(signature) is not bytes:
        raise ValueError(f"expected a detached DER signature for {request.authorizer}")
    error_message = f"invalid detached signature for {request.authorizer} vin {request.input_index}"
    # BIP66's 9–73 byte bound includes the sighash byte added at assembly.
    if not 8 <= len(signature) <= 72:
        raise ValueError(f"{error_message}: expected canonical DER")
    order = SECP256k1.order
    try:
        r, s = sigdecode_der(signature, order)
    except UnexpectedDER as error:
        raise ValueError(f"{error_message}: expected canonical DER") from error
    if not (0 < r < order and 0 < s <= order // 2):
        raise ValueError(f"{error_message}: expected low-S secp256k1 signature")
    try:
        key = VerifyingKey.from_string(request.public_key, curve=SECP256k1)
        key.verify_digest(signature, request.digest, sigdecode=sigdecode_der)
    except BadSignatureError as error:
        raise ValueError(error_message) from error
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


def _check_inputs(previous: tuple[UTXO, ...]) -> None:
    if any(type(coin.vout) is not int or not 0 <= coin.vout < len(coin.parent.outputs) for coin in previous):
        raise ValueError("previous output index is out of range")
    if len({coin.outpoint for coin in previous}) != len(previous):
        raise ValueError("transaction roles must consume distinct outpoints")
    amount(sum(coin.output.value for coin in previous))


def _openable_parent(coin: UTXO, role: str) -> None:
    if coin.parent.version != 2 or not 1 <= len(coin.parent.inputs) <= 4 or coin.vout >= 4:
        raise ValueError(f"{role} parent exceeds the approved covenant opening profile")


def _ordinary_script(coin: UTXO, key: bytes, role: str) -> bytes:
    if not is_compressed_public_key(key):
        raise ValueError(f"expected a compressed {role} public key")
    script = p2pkh_lock(new("ripemd160", sha256(key).digest()).digest())
    if coin.output.script != script:
        raise ValueError(f"{role} must spend an ordinary P2PKH output of the supplied key")
    return script


def _sponsor_change(sponsor: UTXO, sponsor_key: bytes, fee_sats: int) -> tuple[Output, ...]:
    script = _ordinary_script(sponsor, sponsor_key, "sponsor")
    if type(fee_sats) is not int or not 0 < fee_sats <= sponsor.output.value:
        raise ValueError("ordinary sponsor must cover the positive miner fee")
    change = sponsor.output.value - fee_sats
    return (Output(change, script),) if change else ()


def _p2pkh_witness(request: SignRequest, signature: bytes) -> bytes:
    return push(_checked_der(request, signature) + bytes((SIGHASH,))) + push(request.public_key)


def _public_signals(rule_id: bytes, request: SignRequest) -> tuple[str, ...]:
    statement = rule_id + request.digest
    return tuple(str(int.from_bytes(statement[i:i + 16], "big")) for i in range(0, 64, 16))


def _assemble_settlement(tx, rule_id, token_signatures, sponsor, companion, proof_packet, proof_public_signals):
    verifier, verifier_signature = companion
    if not isinstance(proof_public_signals, (tuple, list)) or tuple(proof_public_signals) != _public_signals(rule_id, verifier):
        raise ValueError("proof material uses a different companion signing view or policy")
    _check_proof_packet(proof_packet)
    for vin, (request, _) in enumerate((*token_signatures, sponsor, companion)):
        if request.transaction != tx or request.input_index != vin:
            raise ValueError("the settlement body differs from its signing requests")
    signed = tx
    for request, signature in token_signatures:
        unlock = _constructor(CONSTRUCTOR).emit("cr04-holder-unlock", *request.witness_data,
                                                _checked_der(request, signature))
        signed = signed.with_script(request.input_index, unlock)
    signed = signed.with_script(sponsor[0].input_index, _p2pkh_witness(*sponsor))
    witness = push(_checked_der(verifier, verifier_signature) + bytes((SIGHASH,)))
    return signed.with_script(verifier.input_index, witness + push(verifier.witness_data[0]) + proof_packet)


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
        return _public_signals(self.state_before.rule_id, self.companion_request)

    def assemble(self, *, manager_signature: bytes, sponsor_signature: bytes, companion_signature: bytes,
                 proof_packet: bytes, proof_public_signals: tuple[str, ...] | list[str]) -> Transaction:
        """Check detached signatures and proof statement before assembling its witness."""
        return _assemble_settlement(self.tx, self.state_before.rule_id, ((self.manager_request, manager_signature),),
                                    (self.sponsor_request, sponsor_signature),
                                    (self.companion_request, companion_signature), proof_packet, proof_public_signals)


def _prepare_settlement(*, policy, operation, action, token_inputs, token_signers, token_outputs,
                        sponsor, companion, fee_sats, sponsor_key, companion_key):
    _openable_parent(sponsor, "sponsor")
    change = _sponsor_change(sponsor, sponsor_key, fee_sats)
    if (not policy.approves_verifier(companion.outpoint) or type(companion.output.value) is not int
            or companion.output.value != 0 or proof_field_hash(companion.output.script) != policy.proof_lock_hash):
        raise ValueError("final vin must spend an approved zero-satoshi verifier slot")
    proof_code = _companion_script_code(companion.output.script, companion_key)
    tx = build_spend((*token_inputs, sponsor, companion), (*token_outputs, *change))
    token_code = managed_script_code()
    points = b"".join(txin.outpoint() for txin in tx.inputs)
    ordered = b"".join(output.serialize() for output in tx.outputs)
    sponsor_parent = sponsor.parent.serialize()
    step = f"coloroot-cr04-{operation}"
    count = len(token_inputs)
    token_requests = []
    for vin, (token, (role, key)) in enumerate(zip(token_inputs, token_signers, strict=True)):
        partner = token_inputs[1 - vin].parent.serialize() if count == 2 else b""
        preimage = signing_preimage(tx, vin, token, token_code, SIGHASH)
        witness = (points, partner, sponsor_parent, ordered, action, preimage)
        token_requests.append(signing_request(step, tx, vin, token, role, key, SIGHASH, token_code, witness))
    sponsor_request = signing_request(step, tx, count, sponsor, "sponsor", sponsor_key, SIGHASH, sponsor.output.script)
    proof_preimage = signing_preimage(tx, count + 1, companion, proof_code, SIGHASH)
    proof_request = signing_request(step, tx, count + 1, companion, "verifier", companion_key, SIGHASH, proof_code,
                                    (proof_preimage,))
    return tx, tuple(token_requests), sponsor_request, proof_request


def prepare_management(*, policy: ManagedSettlementPolicy, action: ManagementAction | str, token: UTXO,
                       sponsor: UTXO, companion: UTXO, fee_sats: int, sponsor_key: bytes,
                       companion_key: bytes) -> PreparedManagement:
    """Construct freeze or unfreeze from the caller's exact resolved prevouts."""
    action = ManagementAction(action)
    _check_inputs((token, sponsor, companion))
    state = open_managed_token(token.output, policy)
    if state is None:
        raise ValueError("vin 0 must spend a token under the approved CR04 policy")
    frozen = action is ManagementAction.FREEZE
    if state.frozen == frozen:
        raise ValueError(f"cannot {action} a {'frozen' if state.frozen else 'active'} token")
    successor = managed_token_output(policy, state.owner_key, state.sats, frozen=frozen)
    next_state = replace(state, status=frozen)
    if open_managed_token(successor, policy) != next_state:
        raise ValueError("constructed CR04 successor differs from the requested state transition")
    tx, (manager,), fee, proof = _prepare_settlement(
        policy=policy, operation=action.value, action=action.wire, token_inputs=(token,),
        token_signers=(("manager", policy.manager_key),), token_outputs=(successor,), sponsor=sponsor,
        companion=companion, fee_sats=fee_sats, sponsor_key=sponsor_key, companion_key=companion_key,
    )
    return PreparedManagement(action, tx, state, next_state, fee_sats, manager, fee, proof)


@dataclass(frozen=True)
class PreparedIssuance:
    tx: Transaction
    token_outputs: tuple[ManagedToken, ...]
    fee_sats: int
    issuer_request: SignRequest
    sponsor_request: SignRequest

    def assemble(self, *, issuer_signature: bytes, sponsor_signature: bytes) -> Transaction:
        ordered = ((self.issuer_request, issuer_signature), (self.sponsor_request, sponsor_signature))
        signed = self.tx
        for vin, (request, signature) in enumerate(ordered):
            if request.transaction != self.tx or request.input_index != vin:
                raise ValueError("the issuance body differs from its signing requests")
            signed = signed.with_script(vin, _p2pkh_witness(request, signature))
        return signed


def prepare_issuance(*, policy: ManagedSettlementPolicy, anchor: UTXO, sponsor: UTXO,
                     holder_key: bytes, fee_sats: int, issuer_key: bytes, sponsor_key: bytes) -> PreparedIssuance:
    """Dye the fixed supply from the approved anchor and charge fees to ordinary BSV."""
    _check_inputs((anchor, sponsor))
    if anchor.outpoint != policy.anchor:
        raise ValueError("issuance must spend the locally approved anchor at vin 0")
    issuer_script = _ordinary_script(anchor, issuer_key, "issuer")
    remainder = anchor.output.value - SUPPLY
    if remainder < 0:
        raise ValueError("issuer anchor cannot fund the fixed colored satoshi supply")
    token = managed_token_output(policy, holder_key, SUPPLY)
    issuer_change = (Output(remainder, issuer_script),) if remainder else ()
    sponsor_change = _sponsor_change(sponsor, sponsor_key, fee_sats)
    tx = build_spend((anchor, sponsor), (token, *issuer_change, *sponsor_change))
    step = "coloroot-cr04-issue"
    issuer = signing_request(step, tx, 0, anchor, "issuer", issuer_key, SIGHASH, issuer_script)
    fee = signing_request(step, tx, 1, sponsor, "sponsor", sponsor_key, SIGHASH, sponsor.output.script)
    return PreparedIssuance(tx, (_active_token(token, policy, "issuance output"),), fee_sats, issuer, fee)


@dataclass(frozen=True)
class PreparedTransfer:
    tx: Transaction
    token_outputs: tuple[ManagedToken, ...]
    fee_sats: int
    holder_requests: tuple[SignRequest, ...]
    sponsor_request: SignRequest
    companion_request: SignRequest

    @property
    def companion_preimage(self) -> bytes:
        return self.companion_request.witness_data[0]

    @property
    def public_signals(self) -> tuple[str, ...]:
        return _public_signals(self.token_outputs[0].rule_id, self.companion_request)

    def assemble(self, *, holder_signatures: tuple[bytes, ...], sponsor_signature: bytes, companion_signature: bytes,
                 proof_packet: bytes, proof_public_signals: tuple[str, ...] | list[str]) -> Transaction:
        if len(holder_signatures) != len(self.holder_requests):
            raise ValueError("expected one detached signature per holder input in vin order")
        holders = tuple(zip(self.holder_requests, holder_signatures, strict=True))
        return _assemble_settlement(self.tx, self.token_outputs[0].rule_id, holders,
                                    (self.sponsor_request, sponsor_signature),
                                    (self.companion_request, companion_signature), proof_packet, proof_public_signals)


def _active_token(output: Output, policy: ManagedSettlementPolicy, role: str) -> ManagedToken:
    token = open_managed_token(output, policy)
    if token is None or token.frozen:
        raise ValueError(f"{role} must be an active token under the approved CR04 policy")
    return token


def prepare_transfer(*, policy: ManagedSettlementPolicy, token_inputs: tuple[UTXO, ...],
                     token_outputs: tuple[Output, ...], sponsor: UTXO, companion: UTXO,
                     fee_sats: int, sponsor_key: bytes, companion_key: bytes) -> PreparedTransfer:
    """Prepare 1→1, 1→2, or 2→1 and bind all holder and verifier authorizations."""
    if (len(token_inputs), len(token_outputs)) not in ((1, 1), (1, 2), (2, 1)):
        raise ValueError("expected a CR04 1→1 transfer, 1→2 split, or 2→1 merge")
    _check_inputs((*token_inputs, sponsor, companion))
    if len(token_inputs) == 2:
        for coin in token_inputs:
            _openable_parent(coin, "partner token")
    inputs = tuple(_active_token(coin.output, policy, f"vin {vin}") for vin, coin in enumerate(token_inputs))
    outputs = tuple(_active_token(output, policy, f"vout {vout}") for vout, output in enumerate(token_outputs))
    if sum(token.sats for token in inputs) != sum(token.sats for token in outputs):
        raise ValueError("CR04 transfer must conserve colored satoshis")
    signers = tuple((f"holder-{vin}", token.owner_key) for vin, token in enumerate(inputs))
    tx, holders, fee, proof = _prepare_settlement(
        policy=policy, operation="transfer", action=b"\0", token_inputs=token_inputs, token_signers=signers,
        token_outputs=token_outputs, sponsor=sponsor, companion=companion, fee_sats=fee_sats,
        sponsor_key=sponsor_key, companion_key=companion_key,
    )
    return PreparedTransfer(tx, outputs, fee_sats, holders, fee, proof)
