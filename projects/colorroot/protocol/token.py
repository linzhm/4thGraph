"""ColorRoot token identity, covenant and native holder witness assembly."""

from dataclasses import dataclass
from functools import cache
from hashlib import sha256
from pathlib import Path

from fourthgraph.bsv.pushtx import fixed_key_checksig
from fourthgraph.bsv.script import asm, is_compressed_public_key, push
from fourthgraph.bsv.spend import SignRequest, UTXO, signing_preimage, signing_request
from fourthgraph.bsv.transaction import FORKID, SIGHASH_ALL, Outpoint, Output, Transaction, blob
from fourthgraph.compiler.lowering import compile_word
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.compiler.source import SourceCompiler, evaluate
from fourthgraph.compiler.wordsets import script_word


FORTH = Path(__file__).resolve().parents[1] / "forth"
SOURCE = FORTH / "settlement.fth"
BATCH_SOURCE = SOURCE.with_name("settlement-batch.fth")
SIGHASH = FORKID | SIGHASH_ALL
TAG = b"CR\x02"
BATCH_TAG = b"CR\x03"
BATCH_SLOTS = 6
MAX_UNITS = SUPPLY = 10_000
STATE_SIZE = 136


@cache
def _constructor(filename: str) -> ScriptBuilder:
    return ScriptBuilder.from_file(FORTH / filename)


@dataclass(frozen=True)
class SettlementPolicy:
    anchor: Outpoint
    rule_id: bytes
    proof_lock_hash: bytes

    def identity(self) -> bytes:
        return _identity(TAG, self.anchor, self.rule_id, self.proof_lock_hash)


@dataclass(frozen=True)
class BatchSettlementPolicy:
    anchor: Outpoint
    rule_id: bytes
    verifier_funding_txid: bytes
    proof_lock_hash: bytes

    def identity(self) -> bytes:
        if type(self.proof_lock_hash) is not bytes or len(self.proof_lock_hash) != 32:
            raise ValueError("invalid approved verifier lock-field hash")
        return _identity(BATCH_TAG, self.anchor, self.rule_id, self.verifier_funding_txid)

    def approves_verifier(self, outpoint: Outpoint) -> bool:
        return (outpoint.txid == self.verifier_funding_txid and type(outpoint.vout) is int
                and 0 <= outpoint.vout < BATCH_SLOTS)


def _identity(tag, anchor, rule_id, commitment):
    if (not isinstance(anchor, Outpoint) or type(anchor.vout) is not int
            or not 0 <= anchor.vout < 2**32
            or any(type(digest) is not bytes or len(digest) != 32 for digest in (anchor.txid, rule_id, commitment))):
        raise ValueError("invalid ColorRoot settlement policy identity")
    word = _constructor("token-constructor.fth").words["cr-token-identity"]
    identity, = evaluate(word, tag, anchor.txid, anchor.vout, rule_id, commitment)
    return identity


def make_batch_policy(anchor: Outpoint, rule_id: bytes, batch: Transaction, verifier_lock: bytes) -> BatchSettlementPolicy:
    """Pin a finalized funding transaction with six approved zero-satoshi verifier outputs."""
    if type(verifier_lock) is not bytes or not verifier_lock:
        raise ValueError("expected the approved verifier lock")
    if batch.outputs[:BATCH_SLOTS] != (Output(0, verifier_lock),) * BATCH_SLOTS:
        raise ValueError("batch must start with six approved zero-satoshi verifier outputs")
    policy = BatchSettlementPolicy(anchor, rule_id, batch.txid_wire(), proof_field_hash(verifier_lock))
    policy.identity()
    return policy


@dataclass(frozen=True)
class Token:
    """The token state carried by an exact output under a locally approved policy."""

    anchor: Outpoint
    rule_id: bytes
    owner_key: bytes
    sats: int
    asset_id: bytes

    @property
    def units(self) -> int:
        return self.sats

    @property
    def carrier_sats(self) -> int:
        return self.sats

    @property
    def holder(self) -> bytes:
        return self.owner_key

    @property
    def frozen(self) -> bool | None:
        """Return the management state when the policy exposes one."""
        return None


def proof_field_hash(script: bytes) -> bytes:
    """Hash the serialized CompactSize-prefixed verifier lock field."""
    return sha256(blob(script)).digest()


def _native_context_required(_):
    raise ValueError("ForkID binding requires an executing input")


@cache
def script_code(*, batched: bool = False) -> bytes:
    vocabulary = {
        "unsigned-le": script_word(
            "bytes", "cell", push(b"\x00") + asm("OP_CAT OP_BIN2NUM"),
            lambda value: int.from_bytes(value, "little"),
        ),
        "le16": script_word(
            "cell", "bytes", asm("OP_2 OP_NUM2BIN"),
            lambda value: value.to_bytes(2, "little", signed=True),
        ),
        "bind-forkid-all": script_word(
            "bytes", "cell", asm("OP_HASH256") + fixed_key_checksig(SIGHASH, compact=True),
            _native_context_required, may_fail=True,
        ),
    }
    source = BATCH_SOURCE if batched else SOURCE
    compiler = SourceCompiler(source.read_text(), vocabulary=vocabulary, source_path=source)
    lock = compile_word(compiler.words["settle"], "safe", check_input_ranges=False).script
    depth = 7 if batched else 8
    code = asm(f"OP_DEPTH OP_{depth} OP_NUMEQUALVERIFY") + lock
    if not 253 <= len(code) < 32_768 - STATE_SIZE - 3:
        raise ValueError("compiled token script is outside the ColorRoot CompactSize profile")
    return code


def token_output(policy: SettlementPolicy | BatchSettlementPolicy, owner_key: bytes, value_sats: int) -> Output:
    if type(value_sats) is not int or not 1 <= value_sats <= MAX_UNITS or not is_compressed_public_key(owner_key):
        raise ValueError("invalid token satoshis or compressed holder key")
    return Output(value_sats, _token_script(policy, owner_key))


def _token_script(policy, owner_key):
    code = script_code(batched=isinstance(policy, BatchSettlementPolicy))
    return _constructor("token-constructor.fth").emit("cr-token-lock", policy.identity(), owner_key, code)


def decode_token_script(policy: SettlementPolicy | BatchSettlementPolicy, script: bytes) -> bytes | None:
    """Decode the holder from an exact approved token script."""
    tag = BATCH_TAG if isinstance(policy, BatchSettlementPolicy) else TAG
    if not script.startswith(bytes((0x4c, STATE_SIZE)) + tag):
        return None
    owner = script[105:STATE_SIZE + 2]
    if not is_compressed_public_key(owner) or _token_script(policy, owner) != script:
        raise ValueError("token lock differs from the approved settlement policy")
    return owner


def open_token(output: Output, policy: SettlementPolicy | BatchSettlementPolicy) -> Token | None:
    """Read the token state from a TxOut matching the exact approved lock."""
    owner = decode_token_script(policy, output.script)
    if owner is None:
        return None
    if type(output.value) is not int or not 1 <= output.value <= MAX_UNITS:
        raise ValueError("token satoshis outside the approved range")
    return Token(policy.anchor, policy.rule_id, owner, output.value, policy.identity())


def open_token_lock(policy: SettlementPolicy | BatchSettlementPolicy, output: Output) -> Token | None:
    """Read a TxOut with the legacy policy-first calling convention."""
    return open_token(output, policy)


def token_signing_request(tx: Transaction, vin: int, previous: tuple[UTXO, ...],
                          policy: SettlementPolicy | BatchSettlementPolicy) -> SignRequest:
    """Create an ALL/ForkID holder request and exact previous-output openings."""
    count = len(tx.inputs)
    if count not in (3, 4) or len(previous) != count or not 0 <= vin < count - 2:
        raise ValueError("expected token vin(s), sponsor vin and proof vin")
    if any((txin.txid, txin.vout) != (utxo.outpoint.txid, utxo.vout)
           for txin, utxo in zip(tx.inputs, previous, strict=True)):
        raise ValueError("input vector does not match the supplied parents")
    target, sponsor, proof = previous[vin], previous[-2], previous[-1]
    token = open_token(target.output, policy)
    if token is None:
        raise ValueError("current input is not a ColorRoot token")
    batched = isinstance(policy, BatchSettlementPolicy)
    if batched and not policy.approves_verifier(proof.outpoint):
        raise ValueError("proof vin does not spend an approved batch slot")
    if proof.output.value or proof_field_hash(proof.output.script) != policy.proof_lock_hash:
        raise ValueError("proof vin does not spend the approved zero-sat verifier")
    partner = previous[1 - vin].parent.serialize() if count == 4 else b""
    ordered = b"".join(output.serialize() for output in tx.outputs)
    points = b"".join(txin.outpoint() for txin in tx.inputs)
    code = script_code(batched=batched)
    preimage = signing_preimage(tx, vin, target, code, SIGHASH)
    parent = () if batched else (proof.parent.serialize(),)
    fields = (points, partner, sponsor.parent.serialize(), *parent, ordered, preimage)
    step = "colorroot-sat-batch-settlement" if batched else "colorroot-sat-settlement"
    return signing_request(step, tx, vin, target, "holder", token.owner_key, SIGHASH, code, fields)


def token_unlock(request: SignRequest, der_signature: bytes) -> bytes:
    """Insert the external holder signature before the ForkID preimage."""
    layouts = {"colorroot-sat-settlement": ("cr02-holder-unlock", 6),
               "colorroot-sat-batch-settlement": ("cr03-holder-unlock", 5)}
    layout = layouts.get(request.step)
    if (request.sighash != SIGHASH or request.authorizer != "holder"
            or layout is None or len(request.witness_data) != layout[1]):
        raise ValueError("expected the token's ALL/ForkID holder request")
    entry, _ = layout
    return _constructor("holder-constructor.fth").emit(entry, *request.witness_data, der_signature)
