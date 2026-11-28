"""Fixed-width settlement with open funding and authenticated direct parents."""

from dataclasses import dataclass
from functools import cached_property
from hashlib import sha256

from checkpoint_verifier import _size
from covenant_backtrace import (PROOF_FIELDS, _current_prevouts, _fixed_proof_script, _positive_quantity,
                               _prevouts, fixed_proof_witness)
from mimo_verifier import _pick, _split
from prepared_mint_pair import Policy as MintPairPolicy
from public_inputs import verification_key_point
from route_a_funding import reconstruction_script
from route_d_batch import _build_output, _slice, token_output, token_state
from run_open_verifier_funding_regtest import approve
from settlement_checkpoint import _padding
from shared.script import asm, number, push
from shared.transaction import Input, blob, compact, hash256, preimage_all
from spv_payment import verify_receipt
from statement import fixed, uint
from transfer import COMPACT_SCRIPTCODE, compact_verifier_binding, digest_limbs_script
from verifier import locking_script, unlocking_fields


PROFILE = "prepared-closed-pair"
DOMAIN = b"BSV/CCTP/prepared-closed-pair/v1\0"
MINT_BYTES = 919
COMPANION_BYTES = 847
FUNDING_HEAD = 127
G_CONTEXT = 1021  # Encoded ordered prevouts and full companion ForkID preimage.
G_TRAILER = 7 + G_CONTEXT  # CAT, pushed four-byte locktime, CAT, context.
G_OVERHEAD = 2 + FUNDING_HEAD + G_TRAILER
CLAIM_BYTES = 1 + 36 + FUNDING_HEAD + G_TRAILER + 36
META_BYTES = 73
REMAINDER = 1552 + len(push(bytes(2 * CLAIM_BYTES)))
HOLDER_BYTES = 2015
SUFFIX_BYTES = 1 + REMAINDER + 4 + 2 * (36 + 3 + HOLDER_BYTES + 4) + 1 + 2 * 796 + 4
PREFIX_OVERHEAD = 5 + 36 + 5 + G_OVERHEAD + 4 + 36 + 5 + 5 + 1
MIN_PROGRAM = 65_536
MAX_PROGRAM = 250_000
PAYMENT_HEADER = b"\x02\0\0\0\x04"
SEQUENCE = b"\xff" * 4


def _funding_unlock(head, program, locktime, context):
    """Rejoin a payer's funding fields with the policy's fixed verifier template."""
    return push(head) + program + asm("OP_CAT") + push(locktime) + asm("OP_CAT") + context


def _script_slot(remainder=REMAINDER, inactive=None, *, max_program=MAX_PROGRAM):
    """Transform one fixed-width [claim, program] into its authenticated metadata."""
    if inactive is None:
        inactive = push(bytes(CLAIM_BYTES)) + asm("OP_EQUALVERIFY") + push(bytes(META_BYTES))
    return (
        asm("OP_OVER") + _slice(0, 1) + push(b"\x01") + asm("OP_EQUAL OP_IF OP_SIZE OP_DUP")
        + number(MIN_PROGRAM) + number(max_program + 1) + asm("OP_WITHIN OP_VERIFY")
        # Compute the prefix boundary, padding byte count, and processed length.
        + asm("OP_2 OP_MUL") + number(PREFIX_OVERHEAD) + asm("OP_ADD OP_DUP 64 OP_MOD 119 OP_SWAP OP_SUB 64 OP_MOD 9 OP_ADD")
        + asm("OP_2DUP OP_ADD OP_4 OP_NUM2BIN OP_TOALTSTACK OP_SWAP OP_DROP")
        # Stack is [claim, program, padding size], with the growing prefix on top.
        + _pick(2) + _slice(1, 36) + push(PAYMENT_HEADER) + asm("OP_SWAP OP_CAT")
        + _pick(2) + asm("OP_SIZE OP_NIP") + number(G_OVERHEAD) + asm("OP_ADD OP_4 OP_NUM2BIN")
        + push(b"\xfe") + asm("OP_SWAP OP_CAT OP_CAT") + push(b"\x4c\x7f") + asm("OP_CAT")
        + _pick(3) + _slice(37, FUNDING_HEAD) + asm("OP_CAT") + _pick(2) + asm("OP_CAT")
        + _pick(3) + _slice(37 + FUNDING_HEAD, G_TRAILER) + asm("OP_CAT")
        + push(SEQUENCE) + asm("OP_CAT") + _pick(3) + _slice(CLAIM_BYTES - 36, 36) + asm("OP_CAT")
        + _pick(2) + asm("OP_SIZE OP_NIP") + _pick(2) + asm("OP_ADD")
        + number(7 + remainder) + asm("OP_ADD OP_4 OP_NUM2BIN") + push(b"\xfe") + asm("OP_SWAP OP_CAT OP_CAT")
        + _pick(2) + asm("OP_SIZE OP_NIP OP_4 OP_NUM2BIN") + push(b"\x4e") + asm("OP_SWAP OP_CAT OP_CAT")
        + _pick(2) + asm("OP_CAT OP_OVER OP_1 OP_NUM2BIN OP_CAT OP_SHA256 OP_FROMALTSTACK OP_CAT")
        + _pick(3) + _slice(1, 36) + asm("OP_CAT") + push(b"\x01") + asm("OP_SWAP OP_CAT")
        + asm("OP_TOALTSTACK OP_2DROP OP_DROP OP_FROMALTSTACK OP_ELSE OP_DROP")
        + inactive + asm("OP_ENDIF")
    )


def settlement_relation(root):
    return (
        _current_prevouts(4)
        + asm("OP_OVER") + _slice(36, 36) + asm("OP_OVER") + _slice(68, 36) + asm("OP_EQUALVERIFY")
        + _slice(152, 32) + asm("OP_TOALTSTACK") + _slice(72, 72)
        # Base is [fixed program, proof fields, claims, states, quantities, policy, token outpoints].
        + _pick(4) + _size(2 * CLAIM_BYTES) + _split(CLAIM_BYTES)
        + _pick(PROOF_FIELDS + 7) + _script_slot() + asm("OP_SWAP")
        + _pick(PROOF_FIELDS + 7) + _script_slot() + asm("OP_SWAP OP_CAT OP_TOALTSTACK")
        + _pick(2) + asm("OP_CAT OP_OVER") + _size(32) + asm("OP_SWAP OP_CAT")
        + asm("OP_FROMALTSTACK OP_CAT") + push(DOMAIN + root) + asm("OP_SWAP OP_CAT OP_HASH256 OP_TOALTSTACK")
        + asm("OP_SWAP") + _size(16) + _split(8) + _positive_quantity()
        + asm("OP_SWAP") + _positive_quantity() + asm("OP_ADD OP_ROT") + _size(82) + _split(41)
        + asm("OP_2DUP") + _slice(0, 8) + _positive_quantity() + asm("OP_SWAP")
        + _slice(0, 8) + _positive_quantity() + asm("OP_ADD OP_3 OP_ROLL OP_NUMEQUALVERIFY")
        + _pick(2) + _build_output() + asm("OP_SWAP") + _pick(2) + _build_output()
        + asm("OP_SWAP OP_CAT OP_HASH256 OP_FROMALTSTACK OP_SWAP OP_FROMALTSTACK OP_EQUALVERIFY OP_NIP OP_NIP")
        + number(PROOF_FIELDS + 1) + asm("OP_ROLL OP_DROP") + digest_limbs_script()
    )


@dataclass(frozen=True)
class Opening:
    point: bytes
    units: int
    claim: bytes
    meta: bytes
    private: bytes


def _prefix(claim, program, remainder=REMAINDER, *, max_program=MAX_PROGRAM):
    if len(claim) != CLAIM_BYTES or claim[0] != 1 or not MIN_PROGRAM <= len(program) <= max_program:
        raise ValueError("invalid settlement prefix layout")
    checkpoint = 2 * len(program) + PREFIX_OVERHEAD
    padding = _padding(checkpoint)
    source = claim[1:37]
    head = claim[37:37 + FUNDING_HEAD]
    rest = claim[37 + FUNDING_HEAD:-36]
    prefix = (PAYMENT_HEADER + source + compact(len(program) + G_OVERHEAD)
              + push(head) + program + rest + SEQUENCE + claim[-36:]
              + compact(len(program) + 7 + len(padding) + remainder) + push(program) + bytes([len(padding)]))
    if len(prefix) != checkpoint:
        raise ValueError("noncanonical settlement prefix")
    return prefix, padding


@dataclass(frozen=True)
class Policy(MintPairPolicy):
    @cached_property
    def verifier(self):
        engine = locking_script(self.key, None, projective_g1=True, projective_g2=True,
                                reuse_constants=True)[0]
        return settlement_relation(fixed(self.root, 32)) + _fixed_proof_script() + engine + compact_verifier_binding()

    @cached_property
    def program(self):
        program = reconstruction_script(blob(self.verifier))
        if not MIN_PROGRAM <= len(program) <= MAX_PROGRAM:
            raise ValueError("verifier reconstruction outside supported layout")
        return program

    def opening(self, parent, vout, source=None):
        raw = parent.serialize()
        point = Input(parent.txid_wire(), vout).outpoint()
        units, _ = token_state(parent.outputs[vout], self.digest)
        if source is None:
            if len(raw) != MINT_BYTES or vout != 0 or len(parent.inputs) != 1:
                raise ValueError("unsupported mint parent")
            return Opening(point, units, bytes(CLAIM_BYTES), bytes(META_BYTES),
                           raw + bytes(SUFFIX_BYTES - len(raw) + COMPANION_BYTES))
        if (len(parent.inputs) != 4 or len(parent.outputs) != 2 or len(source.serialize()) != COMPANION_BYTES
                or source.outputs[0].script != self.companion
                or parent.inputs[0].outpoint() != Input(source.txid_wire(), 0).outpoint()):
            raise ValueError("different actual settlement companion")
        script = parent.inputs[0].script
        stops = 2 + FUNDING_HEAD + len(self.program)
        claim = (b"\x01" + parent.inputs[0].outpoint() + script[2:2 + FUNDING_HEAD]
                 + script[stops:] + parent.inputs[1].outpoint())
        prefix, padding = _prefix(claim, self.program)
        length = len(prefix) + len(padding)
        if (raw[:length] != prefix + padding or len(raw) - length != SUFFIX_BYTES
                or any(len(vin.script) != HOLDER_BYTES for vin in parent.inputs[2:])):
            raise ValueError("unsupported signed settlement layout")
        meta = b"\x01" + sha256(prefix).digest() + uint(length, 4) + parent.inputs[0].outpoint()
        return Opening(point, units, claim, meta, raw[length:] + source.serialize())

    def statement(self, openings):
        first, second = openings
        return (DOMAIN + self.root + self.digest + first.point + second.point
                + uint(first.units, 8) + uint(second.units, 8) + first.meta + second.meta)

    def witness(self, tx, companion, verifier, parents, signers, proof, openings, *,
                wire=None, claims=None, claimed_successors=None):
        original = self.statement(openings) if wire is None else wire
        digest = hash256(original)
        public = int.from_bytes(digest[:16], "big"), int.from_bytes(digest[16:], "big")
        point = verification_key_point(self.key.ic, public) or (0, 0)
        fields = (*point, *unlocking_fields(self.key, public, proof, projective_g1=True, projective_g2=True))
        proof_wire = fixed_proof_witness(fields)
        successors = tx.outputs if claimed_successors is None else claimed_successors
        states = b"".join(uint(units, 8) + owner for units, owner in (
            token_state(output, self.digest) for output in successors))
        quantity_offset = len(DOMAIN) + 136
        quantities = original[quantity_offset:quantity_offset + 16]
        prevouts = _prevouts(tx)
        if claims is None:
            claims = b"".join(value.claim for value in openings)
        inputs = (claims, states, quantities, self.digest, prevouts,
                  preimage_all(tx, 1, verifier.outputs[0].value, COMPACT_SCRIPTCODE))
        remainder = proof_wire + b"".join(map(push, inputs))
        g_context = push(prevouts) + push(preimage_all(tx, 0, companion.outputs[0].value, self.companion))
        raw = verifier.serialize()
        funding_head = raw[:-len(blob(self.verifier)) - 4]
        if (len(funding_head) != FUNDING_HEAD or len(g_context) != G_CONTEXT
                or len(remainder) != REMAINDER or verifier.outputs[0].script != self.verifier):
            raise ValueError("noncanonical open funding or verifier witness")
        full = tx.with_script(0, _funding_unlock(funding_head, self.program, raw[-4:], g_context))
        padding = _padding(2 * len(self.program) + PREFIX_OVERHEAD)
        full = full.with_script(1, push(self.program) + push(padding) + asm("OP_DROP") + remainder)
        raw_companion = companion.serialize()
        if len(raw_companion) != COMPANION_BYTES:
            raise ValueError("noncanonical companion funding")
        for vin, ((parent, vout), sign) in enumerate(zip(parents, signers, strict=True), 2):
            previous = parent.outputs[vout]
            holder = (approve(tx, vin, previous, sign) + push(raw_companion) + push(prevouts)
                      + push(preimage_all(tx, vin, previous.value, previous.script)))
            if len(holder) != HOLDER_BYTES:
                raise ValueError("noncanonical holder witness")
            full = full.with_script(vin, holder)
        return full


    def receive(self, chain, payment, parents, txid_wire, vout, units, owner):
        def authenticate(tx, previous):
            if len(tx.inputs) != 4 or len(tx.outputs) != 2:
                return False
            guard, verifier = tx.inputs[:2]
            companion = previous[guard.txid]
            if (guard.vout != 0 or verifier.vout != 0
                    or companion.outputs[0].script != self.companion
                    or previous[verifier.txid].outputs[0].script != self.verifier):
                return False
            # Accept a payment only if this same proving profile opens its vout.
            self.opening(tx, vout, companion)
            return True

        return verify_receipt(chain, payment, parents, txid_wire=txid_wire, vout=vout,
                              expected_output=token_output(self.digest, units, owner), authenticate=authenticate,
                              activation_height=2, minimum_confirmations=2)
