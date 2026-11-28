"""One-token settlement using a Script-authenticated SHA-256 checkpoint."""

from dataclasses import dataclass
from functools import cached_property
from hashlib import sha256

from checkpoint_verifier import _size
from covenant_backtrace import (PROOF_FIELDS, _current_prevouts, _fixed_proof_script,
                               _positive_quantity, _prevouts, fixed_proof_witness)
from mimo_verifier import _pick
from prepared_closed_pair import Opening
from prepared_mint_pair import Policy as FundedPolicy
from public_inputs import verification_key_point
from regtest_support import approve
from route_a_funding import reconstruction_script
from route_d_batch import TOKEN_SIZE, _build_output, _slice, token_output, token_state
from settlement_checkpoint import COMPANION_BYTES, FUNDING_HEAD, META_BYTES, _funding_unlock, _prefix, _script_slot
from shared.script import asm, number, push
from shared.transaction import Input, blob, compact, hash256, preimage_all
from spv_payment import verify_receipt
from statement import public_inputs, uint
from transfer import COMPACT_SCRIPTCODE, compact_verifier_binding, digest_limbs_script
from verifier import locking_script, unlocking_fields


DOMAIN = b"BSV/SPV-token/closed-single/v1\0"
HEADER = b"\x02\x00\x00\x00\x03"
PREVOUTS_BYTES = 108
COMPANION_LOCK_BYTES = COMPANION_BYTES - 134
CONTEXT_BYTES = len(push(bytes(PREVOUTS_BYTES))) + len(push(bytes(159 + COMPANION_LOCK_BYTES)))
CLAIM_BYTES = 1 + 36 + FUNDING_HEAD + 7 + CONTEXT_BYTES + 36
PROOF_BYTES = PROOF_FIELDS * 49
REMAINDER = PROOF_BYTES + sum(len(push(bytes(width))) for width in (
    CLAIM_BYTES, 41, 8, 32, PREVOUTS_BYTES, 157 + len(COMPACT_SCRIPTCODE),
))
HOLDER_BYTES = sum(len(push(bytes(width))) for width in (
    71, COMPANION_BYTES, PREVOUTS_BYTES, 159 + TOKEN_SIZE,
))
MINT_BYTES = 919
OUTPUT_OFFSET = 1 + REMAINDER + 4 + 36 + len(compact(HOLDER_BYTES)) + HOLDER_BYTES + 4
SUFFIX_BYTES = OUTPUT_OFFSET + 1 + 8 + len(compact(TOKEN_SIZE)) + TOKEN_SIZE + 4


def settlement_relation(root):
    inactive = push(bytes(CLAIM_BYTES)) + asm("OP_EQUALVERIFY") + push(bytes(META_BYTES))
    slot = _script_slot(REMAINDER, inactive, header=HEADER, context_width=CONTEXT_BYTES)
    return (
        _current_prevouts(3)
        + asm("OP_OVER") + _slice(36, 36) + asm("OP_OVER") + _slice(68, 36) + asm("OP_EQUALVERIFY")
        + _slice(152, 32) + asm("OP_TOALTSTACK") + _slice(72, 36)
        # [program, proof fields, claim, state, quantity, policy, actual point]
        + _pick(4) + _size(CLAIM_BYTES) + _pick(PROOF_FIELDS + 6) + slot
        + asm("OP_SWAP") + _pick(3) + asm("OP_CAT OP_SWAP OP_CAT") + _pick(1) + _size(32)
        + asm("OP_SWAP OP_CAT") + push(DOMAIN + root) + asm("OP_SWAP OP_CAT OP_HASH256 OP_TOALTSTACK")
        # [program, proof fields, claim, state, quantity, policy]
        + _pick(1) + _size(8) + _positive_quantity()
        + _pick(3) + _size(41) + _slice(0, 8) + _positive_quantity() + asm("OP_NUMEQUALVERIFY")
        + _pick(2) + asm("OP_OVER") + _build_output() + asm("OP_HASH256 OP_FROMALTSTACK OP_SWAP")
        + asm("OP_FROMALTSTACK OP_EQUALVERIFY OP_TOALTSTACK OP_2DROP OP_2DROP")
        + number(PROOF_FIELDS) + asm("OP_ROLL OP_DROP OP_FROMALTSTACK") + digest_limbs_script()
    )


@dataclass(frozen=True)
class Policy(FundedPolicy):
    optimized: bool = False

    @cached_property
    def verifier(self):
        engine = locking_script(self.key, None, projective_g1=True, projective_g2=True,
                                reuse_constants=True, compact_arithmetic=self.optimized)[0]
        return settlement_relation(self.root) + _fixed_proof_script() + engine + compact_verifier_binding()

    @cached_property
    def program(self):
        return reconstruction_script(blob(self.verifier), share_fragments=self.optimized)

    def opening(self, parent, source=None):
        raw = parent.serialize()
        units, _ = token_state(parent.outputs[0], self.digest)
        point = Input(parent.txid_wire(), 0).outpoint()
        if source is None:
            if len(raw) != MINT_BYTES or len(parent.inputs) != 1 or len(parent.outputs) != 1:
                raise ValueError("unexpected mint layout")
            return Opening(point, units, bytes(CLAIM_BYTES), bytes(META_BYTES), raw + bytes(COMPANION_BYTES))
        if (len(parent.inputs) != 3 or len(parent.outputs) != 1 or len(source.serialize()) != COMPANION_BYTES
                or source.outputs[0].script != self.companion
                or parent.inputs[0].outpoint() != Input(source.txid_wire(), 0).outpoint()):
            raise ValueError("different actual companion")
        guard = parent.inputs[0].script
        claim = (b"\x01" + parent.inputs[0].outpoint() + guard[2:2 + FUNDING_HEAD]
                 + guard[2 + FUNDING_HEAD + len(self.program):] + parent.inputs[1].outpoint())
        prefix, padding = _prefix(claim, self.program, REMAINDER, header=HEADER, context_width=CONTEXT_BYTES)
        length = len(prefix) + len(padding)
        if raw[:length] != prefix + padding or len(raw) - length != SUFFIX_BYTES:
            raise ValueError("unexpected settlement layout")
        meta = b"\x01" + sha256(prefix).digest() + uint(length, 4) + parent.inputs[0].outpoint()
        return Opening(point, units, claim, meta, raw[length:] + source.serialize())

    def statement(self, opening):
        return DOMAIN + self.root + self.digest + opening.point + uint(opening.units, 8) + opening.meta

    def proof_wire(self, proof, opening):
        public = public_inputs(self.statement(opening))
        point = verification_key_point(self.key.ic, public) or (0, 0)
        return fixed_proof_witness((*point, *unlocking_fields(
            self.key, public, proof, projective_g1=True, projective_g2=True,
        )))

    def witness(self, tx, companion, verifier, parent, sign, proof, opening, *, declared_output=None):
        return self.with_proof_wire(tx, companion, verifier, parent, sign, self.proof_wire(proof, opening), opening,
                                   declared_output=declared_output)

    def with_proof_wire(self, tx, companion, verifier, parent, sign, proof_wire, opening, *, declared_output=None):
        # Keep the serializer independent of proving so its exact width can be audited.
        if declared_output is None:
            declared_output, = tx.outputs
        units, owner = token_state(declared_output, self.digest)
        states = uint(units, 8) + owner
        prevouts = _prevouts(tx)
        inputs = (opening.claim, states, uint(opening.units, 8), self.digest, prevouts,
                  preimage_all(tx, 1, verifier.outputs[0].value, COMPACT_SCRIPTCODE))
        remainder = proof_wire + b"".join(map(push, inputs))
        context = push(prevouts) + push(preimage_all(tx, 0, companion.outputs[0].value, self.companion))
        raw = verifier.serialize()
        head = raw[:-len(blob(self.verifier)) - 4]
        if (len(head), len(context), len(remainder)) != (FUNDING_HEAD, CONTEXT_BYTES, REMAINDER):
            raise ValueError("incorrect proof or verifier funding width")
        companion_raw = companion.serialize()
        claim = (b"\x01" + tx.inputs[0].outpoint() + head + asm("OP_CAT")
                 + push(raw[-4:]) + asm("OP_CAT") + context + tx.inputs[1].outpoint())
        _, padding = _prefix(claim, self.program, REMAINDER, header=HEADER, context_width=CONTEXT_BYTES)
        guard = _funding_unlock(head, self.program, raw[-4:], context)
        holder = (approve(tx, 2, parent.outputs[0], sign) + push(companion_raw)
                  + push(prevouts) + push(preimage_all(tx, 2, parent.outputs[0].value, parent.outputs[0].script)))
        if len(companion_raw) != COMPANION_BYTES or len(holder) != HOLDER_BYTES:
            raise ValueError("incorrect companion or holder width")
        return (tx.with_script(0, guard).with_script(1, push(self.program) + push(padding) + asm("OP_DROP") + remainder)
                .with_script(2, holder))

    def receive(self, chain, payment, parents, txid_wire, vout, units, owner):
        def authenticate(tx, previous):
            if len(tx.inputs) != 3 or len(tx.outputs) != 1:
                return False
            guard, verifier = tx.inputs[:2]
            companion = previous[guard.txid]
            if (guard.vout != 0 or verifier.vout != 0
                    or companion.outputs[0].script != self.companion
                    or previous[verifier.txid].outputs[0].script != self.verifier):
                return False
            self.opening(tx, companion)
            return True

        return verify_receipt(chain, payment, parents, txid_wire=txid_wire, vout=vout,
                              expected_output=token_output(self.digest, units, owner), authenticate=authenticate,
                              activation_height=2, minimum_confirmations=2)
