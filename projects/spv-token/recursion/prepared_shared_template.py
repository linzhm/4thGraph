"""Closed single-token settlement with an output-authenticated shared checkpoint."""

from dataclasses import dataclass
from functools import cached_property
from hashlib import sha256
from types import SimpleNamespace

from checkpoint_verifier import _size
from covenant_backtrace import _current_prevouts, _fixed_proof_script, _positive_quantity, _prevouts
from fourthgraph_verifier import Verifier, proof_wire_bytes
from mimo_verifier import _pick
from parent_prefix import sha256_continue
from prepared_closed_single import (DOMAIN, HEADER, MINT_BYTES, PREVOUTS_BYTES, PROOF_BYTES,
                                    Policy as ClosedPolicy)
from prepared_closed_pair import Opening
from regtest_support import approve
from route_d_batch import TOKEN_SIZE, _build_output, _slice, token_output, token_state
from settlement_checkpoint import FUNDING_HEAD, META_BYTES, _padding
from shared.script import asm, push
from shared.transaction import Input, Output, Transaction, blob, compact, hash256, preimage_all, preimage_forkid
from shared_template_codec import encode
from shared_template_insert import encode_insert
from spv_payment import verify_receipt
from statement import public_inputs, uint
from transfer import COMPACT_SCRIPTCODE, COMPACT_SUFFIX, _bind_digest_signature, _forkid_digest
from transfer import compact_verifier_binding, digest_limbs_script
from verifier import locking_script


RECEIPT_DOMAIN = b"BSV/SPV-token/shared-template/v1\0"
RECEIPT_SCRIPT = asm("OP_0 OP_RETURN") + push(RECEIPT_DOMAIN) + b"\x20"
RECEIPT_PREFIX = Output(0, RECEIPT_SCRIPT + bytes(32)).serialize()[:-32]
RECEIPT_SIZE = len(RECEIPT_PREFIX) + 32
COMPANION_LOCK_BYTES = 1320
COMPANION_BYTES = COMPANION_LOCK_BYTES + 134
COMPANION_FIELD_OFFSET = COMPANION_BYTES - COMPANION_LOCK_BYTES - 7
PREIMAGE_BYTES = 157 + len(COMPACT_SCRIPTCODE)
CLAIM_BYTES = 37
GUARD_SUFFIX_BYTES = 1 + sum(len(push(bytes(length))) for length in (
    FUNDING_HEAD, 4, CLAIM_BYTES, PREVOUTS_BYTES, PREIMAGE_BYTES,
))
VERIFIER_CONTEXT_BYTES = sum(len(push(bytes(length))) for length in (
    COMPANION_BYTES, META_BYTES, 41, 8, 32, PREVOUTS_BYTES, PREIMAGE_BYTES,
))
HOLDER_BYTES = sum(len(push(bytes(length))) for length in (
    71, COMPANION_BYTES, PREVOUTS_BYTES, 159 + TOKEN_SIZE,
))
VERIFIER_OFFSET = GUARD_SUFFIX_BYTES + 4


def circuit_layout(proof_bytes):
    remainder = proof_bytes + VERIFIER_CONTEXT_BYTES
    holder_offset = VERIFIER_OFFSET + 36 + len(compact(remainder)) + remainder + 4
    output_offset = holder_offset + 36 + len(compact(HOLDER_BYTES)) + HOLDER_BYTES + 4
    suffix_bytes = output_offset + 1 + RECEIPT_SIZE + 8 + len(compact(TOKEN_SIZE)) + TOKEN_SIZE + 4
    return SimpleNamespace(DOMAIN=DOMAIN, MINT_BYTES=MINT_BYTES, VERIFIER_OFFSET=VERIFIER_OFFSET,
                           REMAINDER=remainder, HOLDER_OFFSET=holder_offset, HOLDER_BYTES=HOLDER_BYTES,
                           OUTPUT_OFFSET=output_offset, SUFFIX_BYTES=suffix_bytes, RECEIPT_PREFIX=RECEIPT_PREFIX,
                           RECEIPT_SIZE=RECEIPT_SIZE)


_BASELINE = circuit_layout(PROOF_BYTES)
TEMPLATE_CODECS = ("legacy", "compact", "insert")
REMAINDER, HOLDER_OFFSET, OUTPUT_OFFSET, SUFFIX_BYTES = (
    _BASELINE.REMAINDER, _BASELINE.HOLDER_OFFSET, _BASELINE.OUTPUT_OFFSET, _BASELINE.SUFFIX_BYTES
)


def packed_proof_bytes(layout):
    # Keep the projective circuit and parameters byte-exact using a fixed padding push.
    return max(PROOF_BYTES, proof_wire_bytes(layout))


def receipt_out(verifier_and_token, meta):
    return Output(0, RECEIPT_SCRIPT + hash256(RECEIPT_DOMAIN + verifier_and_token + meta))


def receipt_script():
    """Consume current verifier||token outpoints and metadata, leave serialized TxOut."""
    return (asm("OP_CAT") + push(RECEIPT_DOMAIN) + asm("OP_SWAP OP_CAT OP_HASH256")
            + push(RECEIPT_PREFIX) + asm("OP_SWAP OP_CAT"))


def prefix_parts(template):
    """Serialize fields common to every parent after its actual companion outpoint."""
    program = template.program
    length_field_width = len(compact(len(program) + GUARD_SUFFIX_BYTES + 73))
    width = len(HEADER) + 36 + length_field_width + len(program) + 1
    padding = _padding(width)
    unlock_size = compact(len(program) + 1 + len(padding) + GUARD_SUFFIX_BYTES)
    if len(unlock_size) != length_field_width or not 0 < len(padding) < 76:
        raise ValueError("unstable prefix framing")
    return unlock_size, padding, width + len(padding)


def prefix(template, companion):
    unlock_size, padding, _ = prefix_parts(template)
    return HEADER + companion + unlock_size + template.program + push(padding)


def _guard_context():
    """Use ForkID SINGLE on vin/vout zero with ALL prevouts committed."""
    return (
        asm("OP_DUP") + _size(PREIMAGE_BYTES) + _forkid_digest(0x43) + asm("OP_TOALTSTACK")
        + asm("OP_OVER OP_SIZE 108 OP_NUMEQUALVERIFY OP_HASH256 OP_OVER")
        + _slice(4, 32) + asm("OP_EQUALVERIFY OP_OVER") + _slice(0, 36)
        + asm("OP_OVER") + _slice(68, 36) + asm("OP_EQUALVERIFY")
        + _slice(152, 32) + asm("OP_TOALTSTACK")
    )


def _one_input_funding_layout(output_field_offset):
    """Require the fixed one-input, one-output preparation wire framing."""
    return b"".join(asm("OP_DUP") + _slice(offset, 1) + push(value) + asm("OP_EQUALVERIFY")
                    for offset, value in ((4, b"\x01"), (41, b"\x48"),
                                          (output_field_offset - 9, b"\x01")))


def guard_relation(template, verifier_field):
    unlock_size, padding, length = prefix_parts(template)
    data_push_header = push(template.data)[:-len(template.data)]
    bind_funding = (
        # [template data, decoded verifier field, head, locktime, parent claim, prevouts]
        _pick(4) + asm("OP_SHA256") + push(sha256(verifier_field).digest()) + asm("OP_EQUALVERIFY")
        + _pick(3) + _size(FUNDING_HEAD) + _one_input_funding_layout(FUNDING_HEAD)
        + _pick(5) + asm("OP_CAT") + _pick(3) + _size(4)
        + asm("OP_CAT OP_HASH256") + push(bytes(4)) + asm("OP_CAT")
        + _pick(1) + _slice(36, 36) + asm("OP_EQUALVERIFY")
        + _slice(36, 72) + asm("OP_TOALTSTACK OP_SWAP OP_DROP OP_SWAP OP_DROP OP_SWAP OP_DROP")
        # [template data, parent claim]
        + asm("OP_OVER OP_SHA256") + push(sha256(template.data).digest()) + asm("OP_EQUALVERIFY")
    )
    opening = (
        _size(CLAIM_BYTES) + asm("OP_DUP") + _slice(0, 1) + push(b"\x01") + asm("OP_EQUAL OP_IF")
        + _slice(1, 36) + asm("OP_DUP OP_TOALTSTACK")
        + push(HEADER) + asm("OP_SWAP OP_CAT") + push(unlock_size + data_push_header)
        + asm("OP_CAT OP_SWAP OP_CAT") + template.quote_decoder + asm("OP_CAT")
        + push(bytes([len(padding)])) + asm("OP_CAT OP_SHA256")
        + push(b"\x01") + asm("OP_SWAP OP_CAT") + push(uint(length, 4)) + asm("OP_CAT OP_FROMALTSTACK OP_CAT")
        + asm("OP_ELSE") + push(bytes(CLAIM_BYTES)) + asm("OP_EQUALVERIFY OP_DROP")
        + push(bytes(META_BYTES)) + asm("OP_ENDIF")
    )
    return (_guard_context() + bind_funding + opening
            + asm("OP_FROMALTSTACK OP_SWAP") + receipt_script()
            + asm("OP_HASH256 OP_FROMALTSTACK OP_EQUALVERIFY OP_FROMALTSTACK")
            + _bind_digest_signature(0x43))


def settlement_relation(root, *, proof_padding=None, packed_public=False):
    parent_funding = (
        # [proof fields, source funding, metadata, state, quantity, policy, verifier||token]
        _pick(5) + _size(COMPANION_BYTES)
        + _pick(5) + _slice(0, 1) + push(b"\x01") + asm("OP_EQUAL OP_IF")
        + asm("OP_DUP OP_HASH256") + _pick(6) + _slice(37, 32) + asm("OP_EQUALVERIFY")
        + _one_input_funding_layout(COMPANION_FIELD_OFFSET)
        + asm("OP_DUP") + _slice(COMPANION_FIELD_OFFSET, 3) + push(compact(COMPANION_LOCK_BYTES))
        + asm("OP_EQUALVERIFY") + _slice(COMPANION_FIELD_OFFSET, COMPANION_LOCK_BYTES + 3)
        + asm("OP_SHA256") + _pick(2) + asm("OP_EQUALVERIFY")
        + asm("OP_ELSE OP_SHA256") + push(sha256(bytes(COMPANION_BYTES)).digest())
        + asm("OP_EQUALVERIFY OP_ENDIF")
    )
    if packed_public:
        reverse = asm("OP_1 OP_SPLIT OP_SWAP OP_TOALTSTACK") * 15 + asm("OP_FROMALTSTACK OP_CAT") * 15
        public = asm("16 OP_SPLIT OP_SWAP") + reverse + asm("OP_SWAP") + reverse + asm("OP_CAT")
        if proof_padding is not None:
            public = asm("OP_SWAP") + push(proof_padding) + asm("OP_EQUALVERIFY") + public
    else:
        public = digest_limbs_script()
    return (
        _current_prevouts(3)
        + asm("OP_OVER") + _slice(36, 36) + asm("OP_OVER") + _slice(68, 36) + asm("OP_EQUALVERIFY")
        + _slice(152, 32) + asm("OP_TOALTSTACK") + _slice(36, 72)
        + parent_funding
        + asm("OP_DUP") + _pick(5) + _size(META_BYTES) + receipt_script() + asm("OP_TOALTSTACK")
        + _slice(36, 36) + _pick(2) + _size(8) + asm("OP_CAT") + _pick(4) + asm("OP_CAT")
        + asm("OP_OVER") + _size(32) + asm("OP_SWAP OP_CAT") + push(DOMAIN + root)
        + asm("OP_SWAP OP_CAT OP_HASH256 OP_TOALTSTACK")
        + _pick(1) + _positive_quantity() + _pick(3) + _size(41) + _slice(0, 8) + _positive_quantity()
        + asm("OP_NUMEQUALVERIFY") + _pick(2) + asm("OP_OVER") + _build_output()
        # Both outputs are reconstructed in order, then checked under ForkID ALL.
        + asm("OP_FROMALTSTACK OP_SWAP OP_FROMALTSTACK OP_SWAP OP_CAT OP_HASH256")
        + asm("OP_FROMALTSTACK OP_EQUALVERIFY OP_TOALTSTACK OP_2DROP OP_2DROP OP_DROP OP_FROMALTSTACK")
        + public
    )


@dataclass(frozen=True)
class Policy(ClosedPolicy):
    optimized: bool = True
    backend: Verifier | None = None
    template_codec: str = "legacy"

    def __post_init__(self):
        if self.backend is not None and self.backend.key != self.key:
            raise ValueError("the 4thGraph verifier key differs from the token policy key")
        if self.template_codec not in TEMPLATE_CODECS:
            raise ValueError("unknown shared template codec")

    @cached_property
    def wire(self):
        return _BASELINE if self.backend is None else circuit_layout(packed_proof_bytes(self.backend.layout))

    @property
    def proof_padding(self):
        if self.backend is None:
            return None
        slack = packed_proof_bytes(self.backend.layout) - proof_wire_bytes(self.backend.layout)
        return bytes(slack - 1) if slack else None

    def relation(self):
        return settlement_relation(self.root, proof_padding=self.proof_padding, packed_public=self.backend is not None)

    @cached_property
    def verifier(self):
        if self.backend is not None:
            return self.relation() + self.backend.script + compact_verifier_binding()
        engine = locking_script(self.key, None, projective_g1=True, projective_g2=True,
                                reuse_constants=True, compact_arithmetic=True)[0]
        return self.relation() + _fixed_proof_script() + engine + compact_verifier_binding()

    def proof_wire(self, proof, opening):
        if self.backend is None:
            return super().proof_wire(proof, opening)
        wire = self.backend.witness(public_inputs(self.statement(opening)), proof)
        padding = self.proof_padding
        return wire if padding is None else wire + push(padding)

    @cached_property
    def template(self):
        field = blob(self.verifier)
        if self.template_codec == "insert":
            return encode_insert(field)
        return encode(field, compact=self.template_codec == "compact")

    @property
    def program(self):
        return self.template.program

    @cached_property
    def companion(self):
        script = guard_relation(self.template, blob(self.verifier)) + COMPACT_SUFFIX
        budget = COMPANION_LOCK_BYTES - len(script)
        for size in range(max(0, budget - 6), budget):
            padding = push(bytes(size)) + asm("OP_DROP")
            if len(padding) == budget:
                return padding + script
        raise ValueError(f"companion program {len(script)} does not fit {COMPANION_LOCK_BYTES} bytes")

    def opening(self, parent, source=None):
        if source is None:
            mint = super().opening(parent)
            return Opening(mint.point, mint.units, bytes(CLAIM_BYTES), mint.meta, parent.serialize())
        if (len(parent.inputs) != 3 or len(parent.outputs) != 2 or len(source.serialize()) != COMPANION_BYTES
                or source.outputs[0].script != self.companion
                or parent.inputs[0].outpoint() != Input(source.txid_wire(), 0).outpoint()
                or parent.inputs[1].vout != 0 or len(parent.inputs[1].script) != self.wire.REMAINDER
                or len(parent.inputs[2].script) != HOLDER_BYTES):
            raise ValueError("different actual companion")
        receipt = parent.outputs[0].serialize()
        if len(receipt) != RECEIPT_SIZE or not receipt.startswith(RECEIPT_PREFIX):
            raise ValueError("different checkpoint receipt layout")
        units, _ = token_state(parent.outputs[1], self.digest)
        raw = parent.serialize()
        point = Input(parent.txid_wire(), 1).outpoint()
        actual_companion = parent.inputs[0].outpoint()
        full_prefix = prefix(self.template, actual_companion)
        length = len(full_prefix)
        padding = prefix_parts(self.template)[1]
        if not raw.startswith(full_prefix) or len(raw) - length != self.wire.SUFFIX_BYTES:
            raise ValueError("unexpected single-template settlement layout")
        meta = b"\x01" + sha256(full_prefix[:-len(padding)]).digest() + uint(length, 4) + actual_companion
        if sha256(sha256_continue(meta[1:33], length, raw[length:])).digest() != parent.txid_wire():
            raise ValueError("invalid continued parent txid")
        return Opening(point, units, b"\x01" + actual_companion, meta, raw[length:])

    def draft(self, companion, verifier, parents, payouts, *, opening):
        ((parent, vout),), ((units, owner),) = parents, payouts
        inputs = (Input(companion.txid_wire(), 0), Input(verifier.txid_wire(), 0), Input(parent.txid_wire(), vout))
        output = receipt_out(inputs[1].outpoint() + inputs[2].outpoint(), opening.meta)
        return Transaction(inputs, (output, token_output(self.digest, units, owner)))

    def witness(self, tx, companion, verifier, parent, sign, proof, opening, *, source=None, declared_output=None):
        return self.with_proof_wire(tx, companion, verifier, parent, sign, self.proof_wire(proof, opening), opening, source=source,
                                    declared_output=declared_output)

    def with_proof_wire(self, tx, companion, verifier, parent, sign, proof_wire, opening, *,
                        source=None, declared_output=None):
        output = tx.outputs[1] if declared_output is None else declared_output
        units, owner = token_state(output, self.digest)
        prevouts = _prevouts(tx)
        receipt_preimage = preimage_forkid(tx, 0, companion.outputs[0].value, COMPACT_SCRIPTCODE, 0x43)
        verifier_preimage = preimage_all(tx, 1, verifier.outputs[0].value, COMPACT_SCRIPTCODE)
        raw = verifier.serialize()
        head = raw[:-len(blob(self.verifier))-4]
        padding = prefix_parts(self.template)[1]
        guard = self.program + push(padding) + asm("OP_DROP") + b"".join(map(push, (
            head, raw[-4:], opening.claim, prevouts, receipt_preimage,
        )))
        proof = proof_wire + b"".join(map(push, (
            bytes(COMPANION_BYTES) if source is None else source.serialize(),
            opening.meta, uint(units, 8) + owner, uint(opening.units, 8), self.digest, prevouts, verifier_preimage,
        )))
        previous = parent.outputs[tx.inputs[2].vout]
        holder = (approve(tx, 2, previous, sign) + push(companion.serialize()) + push(prevouts)
                  + push(preimage_all(tx, 2, previous.value, previous.script)))
        if (len(guard), len(proof), len(holder)) != (
                len(self.program) + len(push(padding)) + GUARD_SUFFIX_BYTES, self.wire.REMAINDER, HOLDER_BYTES):
            raise ValueError("incorrect shared-template witness width")
        return tx.with_script(0, guard).with_script(1, proof).with_script(2, holder)

    def receive(self, chain, payment, parents, txid_wire, vout, units, owner):
        def authenticate(tx, previous):
            if len(tx.inputs) != 3 or len(tx.outputs) != 2:
                return False
            guard, verifier = tx.inputs[:2]
            companion = previous[guard.txid]
            if (guard.vout != 0 or verifier.vout != 0 or companion.outputs[0].script != self.companion
                    or previous[verifier.txid].outputs[0].script != self.verifier):
                return False
            self.opening(tx, companion)
            return True

        return verify_receipt(chain, payment, parents, txid_wire=txid_wire, vout=vout,
                              expected_output=token_output(self.digest, units, owner), authenticate=authenticate,
                              activation_height=2, minimum_confirmations=2)
