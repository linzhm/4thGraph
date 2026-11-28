"""Use the two-mint Groth16 opening in a payer-funded token settlement."""

from dataclasses import dataclass
from functools import cached_property

from checkpoint_verifier import _size
from covenant_backtrace import (_current_prevouts, _fixed_proof_script, _positive_quantity,
                               _prevouts, fixed_proof_witness)
from mimo_verifier import _pick, _split
from public_inputs import verification_key_point
from route_d_batch import _build_output, _slice, policy_digest, token_output, token_state
from run_open_verifier_funding_regtest import approve
from settlement_checkpoint import checkpointed_companion, funding_program
from shared.script import asm, push
from shared.transaction import Input, Transaction, hash256, preimage_all
from spv_payment import verify_receipt
from statement import fixed, uint
from transfer import COMPACT_SCRIPTCODE, compact_verifier_binding, digest_limbs_script, verifier_input_guard
from verifier import VerificationKey, locking_script, unlocking_fields


PROFILE = "prepared-mint-pair"
DOMAIN = b"BSV/CCTP/prepared-mint-pair/v1\0"


def settlement_relation(root):
    # Main stack after current transaction authentication:
    # [proof fields..., successor states, quantities, policy, prevouts, preimage].
    return (
        _current_prevouts(4)
        + asm("OP_OVER") + _slice(36, 36) + asm("OP_OVER") + _slice(68, 36) + asm("OP_EQUALVERIFY")
        + _slice(152, 32) + asm("OP_TOALTSTACK")
        + _slice(72, 72) + _pick(2) + asm("OP_CAT OP_OVER") + _size(32) + asm("OP_SWAP OP_CAT")
        + push(DOMAIN + root) + asm("OP_SWAP OP_CAT OP_HASH256 OP_TOALTSTACK")
        # Check the positive uint64 inputs and the full ordered successor vector.
        + asm("OP_SWAP") + _size(16) + _split(8) + _positive_quantity()
        + asm("OP_SWAP") + _positive_quantity() + asm("OP_ADD OP_ROT") + _size(82) + _split(41)
        + asm("OP_2DUP") + _slice(0, 8) + _positive_quantity() + asm("OP_SWAP")
        + _slice(0, 8) + _positive_quantity() + asm("OP_ADD OP_3 OP_ROLL OP_NUMEQUALVERIFY")
        + _pick(2) + _build_output() + asm("OP_SWAP") + _pick(2) + _build_output()
        + asm("OP_SWAP OP_CAT OP_HASH256 OP_FROMALTSTACK OP_SWAP OP_FROMALTSTACK OP_EQUALVERIFY OP_NIP")
        + digest_limbs_script()
    )


@dataclass(frozen=True)
class Policy:
    root: bytes
    key: VerificationKey

    @cached_property
    def verifier(self):
        engine = locking_script(self.key, None, projective_g1=True, projective_g2=True,
                                reuse_constants=True)[0]
        return settlement_relation(fixed(self.root, 32)) + _fixed_proof_script() + engine + compact_verifier_binding()

    @cached_property
    def companion(self):
        return verifier_input_guard(self.verifier, input_index=1) + asm("OP_1")

    @cached_property
    def digest(self):
        return policy_digest(self.companion)

    def statement(self, parents):
        first, second = parents
        points = b"".join(Input(parent.txid_wire(), vout).outpoint() for parent, vout in (first, second))
        quantities = b"".join(uint(token_state(parent.outputs[vout], self.digest)[0], 8)
                              for parent, vout in (first, second))
        return DOMAIN + self.root + self.digest + points + quantities

    def draft(self, companion, verifier, parents, payouts):
        inputs = (Input(companion.txid_wire(), 0), Input(verifier.txid_wire(), 0),
                  *(Input(parent.txid_wire(), vout) for parent, vout in parents))
        return Transaction(inputs, tuple(token_output(self.digest, units, owner) for units, owner in payouts))

    def witness(self, tx, companion, verifier, parents, signers, proof, *, statement=None, funding_material=None):
        wire = self.statement(parents) if statement is None else statement
        digest = hash256(wire)
        public = int.from_bytes(digest[:16], "big"), int.from_bytes(digest[16:], "big")
        point = verification_key_point(self.key.ic, public) or (0, 0)
        fields = (*point, *unlocking_fields(self.key, public, proof, projective_g1=True, projective_g2=True))
        proof_wire = fixed_proof_witness(fields)
        states = b"".join(uint(units, 8) + owner for units, owner in (
            token_state(output, self.digest) for output in tx.outputs))
        quantities = wire[-16:]
        prevouts = _prevouts(tx)
        materials = b"".join(map(push, (states, quantities, wire[len(DOMAIN)+32:len(DOMAIN)+64], prevouts,
                            preimage_all(tx, 1, verifier.outputs[0].value, COMPACT_SCRIPTCODE))))
        if funding_material is None:
            funding_material, _ = funding_program(verifier)
        companion_output = companion.outputs[0]
        companion_preimage = preimage_all(tx, 0, companion_output.value, companion_output.script)
        companion_script, _ = checkpointed_companion(tx, funding_material, push(prevouts) + push(companion_preimage))
        full = tx.with_script(0, companion_script).with_script(1, proof_wire + materials)
        for vin, ((parent, vout), sign) in enumerate(zip(parents, signers, strict=True), 2):
            previous = parent.outputs[vout]
            holder = (approve(tx, vin, previous, sign) + push(companion.serialize()) + push(prevouts)
                      + push(preimage_all(tx, vin, previous.value, previous.script)))
            full = full.with_script(vin, holder)
        return full

    def receive(self, chain, payment, parents, txid_wire, vout, units, owner):
        def authenticate(tx, previous):
            if len(tx.inputs) != 4 or len(tx.outputs) != 2:
                return False
            return all(actual.vout == 0 and previous[actual.txid].outputs[0].script == expected
                       for actual, expected in zip(tx.inputs[:2], (self.companion, self.verifier), strict=True))

        return verify_receipt(chain, payment, parents, txid_wire=txid_wire, vout=vout,
                              expected_output=token_output(self.digest, units, owner), authenticate=authenticate,
                              activation_height=2, minimum_confirmations=2)
