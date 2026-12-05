"""ColorRoot SAT-valued token covenant and native holder witness assembly."""

from dataclasses import dataclass
from functools import cache
from hashlib import sha256
from pathlib import Path

from fourthgraph.bsv.pushtx import fixed_key_checksig
from fourthgraph.bsv.script import asm, is_compressed_public_key, push
from fourthgraph.bsv.spend import SignRequest, UTXO, signing_preimage, signing_request
from fourthgraph.bsv.transaction import FORKID, SIGHASH_ALL, Outpoint, Output, Transaction, blob
from fourthgraph.compiler.lowering import compile_word
from fourthgraph.compiler.source import SourceCompiler
from fourthgraph.compiler.wordsets import script_word


SOURCE = Path(__file__).resolve().parents[1] / "forth" / "settlement.fth"
SIGHASH = FORKID | SIGHASH_ALL
TAG = b"CR\x02"
MAX_UNITS = SUPPLY = 10_000
STATE_SIZE = 136
SEPARATOR = asm("OP_CODESEPARATOR")


@dataclass(frozen=True)
class SettlementPolicy:
    anchor: Outpoint
    rule_id: bytes
    proof_lock_hash: bytes

    def identity(self) -> bytes:
        if (not isinstance(self.anchor, Outpoint) or type(self.anchor.vout) is not int
                or not 0 <= self.anchor.vout < 2**32
                or any(type(digest) is not bytes or len(digest) != 32
                       for digest in (self.anchor.txid, self.rule_id, self.proof_lock_hash))):
            raise ValueError("invalid ColorRoot settlement policy identity")
        return (TAG + self.anchor.txid + self.anchor.vout.to_bytes(4, "little")
                + self.rule_id + self.proof_lock_hash)


@dataclass(frozen=True)
class Token:
    anchor: Outpoint
    rule_id: bytes
    owner_key: bytes
    sats: int


def proof_field_hash(script: bytes) -> bytes:
    """Hash the serialized CompactSize-prefixed verifier lock field."""
    return sha256(blob(script)).digest()


def _native_context_required(_):
    raise ValueError("ForkID binding requires an executing input")


@cache
def script_code() -> bytes:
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
    compiler = SourceCompiler(SOURCE.read_text(), vocabulary=vocabulary, source_path=SOURCE)
    lock = compile_word(compiler.words["settle"], "safe", check_input_ranges=False).script
    code = asm("OP_DEPTH OP_8 OP_NUMEQUALVERIFY") + lock
    if not 253 <= len(code) < 32_768 - STATE_SIZE - 3:
        raise ValueError("compiled token script is outside the demo CompactSize profile")
    return code


def token_output(policy: SettlementPolicy, owner_key: bytes, value_sats: int) -> Output:
    if type(value_sats) is not int or not 1 <= value_sats <= MAX_UNITS or not is_compressed_public_key(owner_key):
        raise ValueError("invalid token satoshis or compressed holder key")
    return Output(value_sats, _token_script(policy, owner_key))


def _token_script(policy, owner_key):
    return push(policy.identity() + owner_key) + SEPARATOR + script_code()


def decode_token_script(policy: SettlementPolicy, script: bytes) -> bytes | None:
    """Decode the holder from an exact approved token script."""
    if not script.startswith(bytes((0x4c, STATE_SIZE)) + TAG):
        return None
    owner = script[105:STATE_SIZE + 2]
    if not is_compressed_public_key(owner) or _token_script(policy, owner) != script:
        raise ValueError("token lock differs from the approved settlement policy")
    return owner


def open_token_lock(policy: SettlementPolicy, output: Output) -> Token | None:
    """Open the holder and amount at a resolved TxOut."""
    owner = decode_token_script(policy, output.script)
    if owner is None:
        return None
    if type(output.value) is not int or not 1 <= output.value <= MAX_UNITS:
        raise ValueError("token satoshis outside the approved range")
    return Token(policy.anchor, policy.rule_id, owner, output.value)


def token_signing_request(tx: Transaction, vin: int, previous: tuple[UTXO, ...],
                          policy: SettlementPolicy) -> SignRequest:
    """Create an ALL/ForkID holder request and exact previous-output openings."""
    count = len(tx.inputs)
    if count not in (3, 4) or len(previous) != count or not 0 <= vin < count - 2:
        raise ValueError("expected token vin(s), sponsor vin and proof vin")
    if any((txin.txid, txin.vout) != (utxo.outpoint.txid, utxo.vout)
           for txin, utxo in zip(tx.inputs, previous, strict=True)):
        raise ValueError("input vector does not match the supplied parents")
    target, sponsor, proof = previous[vin], previous[-2], previous[-1]
    token = open_token_lock(policy, target.output)
    if token is None:
        raise ValueError("current input is not a ColorRoot token")
    if proof.output.value or proof_field_hash(proof.output.script) != policy.proof_lock_hash:
        raise ValueError("proof vin does not spend the approved zero-sat verifier")
    partner = previous[1 - vin].parent.serialize() if count == 4 else b""
    ordered = b"".join(output.serialize() for output in tx.outputs)
    points = b"".join(txin.outpoint() for txin in tx.inputs)
    preimage = signing_preimage(tx, vin, target, script_code(), SIGHASH)
    fields = (points, partner, sponsor.parent.serialize(), proof.parent.serialize(), ordered, preimage)
    return signing_request("colorroot-sat-settlement", tx, vin, target, "holder", token.owner_key, SIGHASH,
                           script_code(), fields)


def token_unlock(request: SignRequest, der_signature: bytes) -> bytes:
    """Insert the external holder signature before the ForkID preimage."""
    if request.sighash != SIGHASH or request.authorizer != "holder" or len(request.witness_data) != 6:
        raise ValueError("expected the token's ALL/ForkID holder request")
    *fields, preimage = request.witness_data
    return b"".join(push(field) for field in (*fields, der_signature + bytes([SIGHASH]), preimage))
