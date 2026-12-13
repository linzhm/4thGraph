"""Replay the opt-in batch covenant with actual inputs and an isolated verifier lock."""

from dataclasses import replace
from hashlib import new, sha256
import unittest

from fourthgraph.benchmark.validation import chain_verdict
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.native_payments import p2pkh_lock
from fourthgraph.bsv.script import asm, push, script_operations
from projects.coloroot.protocol.spend import UTXO, build_spend, signing_preimage, signing_request
from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, blob, hash256
from fourthgraph.replay.workflow import TestKeys

from contract import (
    SIGHASH, SettlementPolicy, make_batch_policy, open_token_lock, proof_field_hash,
    script_code, token_output, token_signing_request, token_unlock,
)


class BatchVerifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if chain_metadata()["commit"] != CONTEXT_PIN:
            raise RuntimeError("install the pinned chain-gang engine before replaying the covenant")

    def setUp(self):
        self.keys = TestKeys()
        owner_hash = new("ripemd160", sha256(self.keys.public["settle"]).digest()).digest()
        self.sponsor_lock = p2pkh_lock(owner_hash)
        # The test verifier requires an ALL/ForkID signature over the draft.
        # Keep the lock large enough to compare opening it with referencing its outpoint.
        self.proof_lock = (asm("OP_0 OP_IF") + push(b"q" * 70_000) + asm("OP_ENDIF")
                           + push(self.keys.public["operator"]) + asm("OP_CHECKSIG"))
        self.anchor = Outpoint(b"a" * 32, 0)
        self.rule = sha256(b"colorroot batch covenant test").digest()
        self.ordinal = 0
        # Output 6 has the same lock so the rejection depends on the approved slot range.
        self.batch = self.funding(*(Output(0, self.proof_lock) for _ in range(7)))
        self.policy = make_batch_policy(self.anchor, self.rule, self.batch, self.proof_lock)

    def funding(self, *outputs):
        self.ordinal += 1
        marker = sha256(self.ordinal.to_bytes(4, "little")).digest()
        return Transaction((Input(marker, 0),), outputs)

    def token(self, sats, holder, policy=None):
        return token_output(policy or self.policy, self.keys.public[holder], sats)

    def unsigned(self, inputs, outputs, slot):
        sponsor = UTXO(self.funding(Output(50_000, self.sponsor_lock)), 0)
        previous = (*inputs, sponsor, UTXO(self.batch, slot))
        return build_spend(previous, (*outputs, Output(49_000, self.sponsor_lock))), previous

    def unchecked_batch_request(self, tx, previous, vin, holder):
        # Exercise the covenant even when a production signer would reject the draft.
        code = script_code(batched=True)
        partner = previous[1 - vin].parent.serialize() if len(previous) == 4 else b""
        fields = (
            b"".join(txin.outpoint() for txin in tx.inputs), partner, previous[-2].parent.serialize(),
            b"".join(output.serialize() for output in tx.outputs),
            signing_preimage(tx, vin, previous[vin], code, SIGHASH),
        )
        return signing_request("colorroot-sat-batch-settlement", tx, vin, previous[vin], "holder",
                               self.keys.public[holder], SIGHASH, code, fields)

    def seal(self, draft, previous, holders, *, policy=None, unchecked=False):
        policy = policy or self.policy
        tx = draft
        for vin, holder in enumerate(holders):
            request = (self.unchecked_batch_request(draft, previous, vin, holder) if unchecked
                       else token_signing_request(draft, vin, previous, policy))
            signature = self.keys.sign(replace(request, authorizer=holder))
            tx = tx.with_script(vin, token_unlock(request, signature))
        for vin in range(len(holders), len(previous)):
            parent = previous[vin]
            sponsor = parent.output.script == self.sponsor_lock
            signer = "settle" if sponsor else "operator"
            key = self.keys.public[signer]
            request = signing_request("batch-contract-test", draft, vin, parent, signer,
                                      key, SIGHASH, parent.output.script)
            unlock = push(self.keys.sign(request) + bytes([SIGHASH]))
            tx = tx.with_script(vin, unlock + push(key) if sponsor else unlock)
        return tx

    def replay(self, tx, previous, expected=True):
        self.assertEqual(chain_verdict(tx, tuple(utxo.parent for utxo in previous)), expected)
        return tx

    def batch_input_results(self, tx, previous):
        from tx_engine import Context, Script

        results = []
        for vin, parent in enumerate(previous):
            code = script_code(batched=True) if vin < len(previous) - 2 else parent.output.script
            digest = hash256(signing_preimage(tx, vin, parent, code, SIGHASH))
            context = Context(Script.parse(blob(tx.inputs[vin].script)),
                              lock_script=Script.parse(blob(parent.output.script)),
                              tx_version=tx.version, z=digest)
            results.append(context.evaluate(quiet=True))
        return tuple(results)

    def test_all_six_slots_settle_full_payment_split_and_distinct_parent_merge(self):
        issued = self.funding(self.token(10_000, "alice"))
        draft, previous = self.unsigned((UTXO(issued, 0),), (self.token(10_000, "bob"),), 0)
        payment = self.replay(self.seal(draft, previous, ("alice",)), previous)
        draft, previous = self.unsigned((UTXO(payment, 0),), (self.token(10_000, "alice"),), 1)
        respend = self.replay(self.seal(draft, previous, ("bob",)), previous)
        draft, previous = self.unsigned((UTXO(respend, 0),),
                                        (self.token(4_000, "bob"), self.token(6_000, "review")), 2)
        split = self.replay(self.seal(draft, previous, ("alice",)), previous)
        draft, previous = self.unsigned((UTXO(split, 0),), (self.token(4_000, "alice"),), 3)
        left = self.replay(self.seal(draft, previous, ("bob",)), previous)
        draft, previous = self.unsigned((UTXO(split, 1),), (self.token(6_000, "bob"),), 4)
        right = self.replay(self.seal(draft, previous, ("review",)), previous)
        self.assertNotEqual(left.txid_wire(), right.txid_wire())
        draft, previous = self.unsigned((UTXO(left, 0), UTXO(right, 0)),
                                        (self.token(10_000, "review"),), 5)
        merge = self.replay(self.seal(draft, previous, ("alice", "bob")), previous)
        lifecycle = (payment, respend, split, left, right, merge)
        self.assertEqual(tuple((tx.inputs[-1].txid, tx.inputs[-1].vout) for tx in lifecycle),
                         tuple((self.batch.txid_wire(), slot) for slot in range(6)))
        self.assertEqual(tuple(open_token_lock(self.policy, out).sats for out in split.outputs[:2]), (4_000, 6_000))
        self.assertEqual(open_token_lock(self.policy, merge.outputs[0]).sats, 10_000)

    def test_approved_batch_opens_all_six_zero_satoshi_verifiers(self):
        invalid = (
            self.batch.outputs[:5],
            (*self.batch.outputs[:5], Output(1, self.proof_lock)),
            (*self.batch.outputs[:5], Output(0, asm("OP_1"))),
        )
        for outputs in invalid:
            with self.subTest(outputs=len(outputs), last_value=outputs[-1].value):
                with self.assertRaisesRegex(ValueError, "six approved zero-satoshi verifier outputs"):
                    make_batch_policy(self.anchor, self.rule, replace(self.batch, outputs=outputs), self.proof_lock)

    def test_covenant_rejects_different_batch_and_out_of_range_slot_with_live_signatures(self):
        source = UTXO(self.funding(self.token(10_000, "alice")), 0)
        draft, previous = self.unsigned((source,), (self.token(10_000, "bob"),), 0)
        control = self.replay(self.seal(draft, previous, ("alice",)), previous)
        self.assertEqual(self.batch_input_results(control, previous), (True, True, True))
        other_batch = self.funding(*self.batch.outputs)
        for name, proof in (("different funding", UTXO(other_batch, 0)), ("slot 6", UTXO(self.batch, 6))):
            with self.subTest(proof=name):
                changed_parents = (*previous[:-1], proof)
                changed = build_spend(changed_parents, draft.outputs)
                with self.assertRaisesRegex(ValueError, "does not spend an approved batch slot"):
                    token_signing_request(changed, 0, changed_parents, self.policy)
                signed = self.seal(changed, changed_parents, ("alice",), unchecked=True)
                self.replay(signed, changed_parents, expected=False)
                self.assertEqual(self.batch_input_results(signed, changed_parents), (False, True, True))

    def test_actual_last_vin_and_verifier_witness_are_both_required(self):
        source = UTXO(self.funding(self.token(10_000, "alice")), 0)
        draft, previous = self.unsigned((source,), (self.token(10_000, "bob"),), 3)
        signed = self.seal(draft, previous, ("alice",))
        self.replay(signed, previous)
        missing = signed.with_script(2, b"")
        self.replay(missing, previous, expected=False)
        self.assertEqual(self.batch_input_results(missing, previous), (True, True, False))
        reordered = (source, previous[-1], previous[-2])
        changed = build_spend(reordered, draft.outputs)
        with self.assertRaisesRegex(ValueError, "does not spend an approved batch slot"):
            token_signing_request(changed, 0, reordered, self.policy)
        signed = self.seal(changed, reordered, ("alice",), unchecked=True)
        self.replay(signed, reordered, expected=False)
        self.assertEqual(self.batch_input_results(signed, reordered), (False, True, True))

    def test_verifier_signature_binds_the_ordered_merge_input_vector(self):
        left = UTXO(self.funding(self.token(4_000, "alice")), 0)
        right = UTXO(self.funding(self.token(6_000, "bob")), 0)
        draft, previous = self.unsigned((left, right), (self.token(10_000, "review"),), 5)
        original = self.replay(self.seal(draft, previous, ("alice", "bob")), previous)
        reordered = (right, left, *previous[2:])
        changed = build_spend(reordered, draft.outputs)
        resigned = self.replay(self.seal(changed, reordered, ("bob", "alice")), reordered)
        reused = resigned.with_script(3, original.inputs[3].script)
        self.replay(reused, reordered, expected=False)
        self.assertEqual(self.batch_input_results(reused, reordered), (True, True, True, False))

    def test_holder_witnesses_omit_the_batch_parent_and_legacy_script_stays_pinned(self):
        self.assertEqual(sha256(script_code()).hexdigest(),
                         "59431da83d03471d2e21ce9d2fa9371d28f2bbf5be06a51c4a4febace385d90f")
        self.assertNotEqual(script_code(), script_code(batched=True))
        legacy = SettlementPolicy(self.anchor, self.rule, proof_field_hash(self.proof_lock))
        parent_push = push(self.batch.serialize())
        holder_script_sizes = []
        for policy, includes_parent in ((self.policy, False), (legacy, True)):
            left = UTXO(self.funding(self.token(4_000, "alice", policy)), 0)
            right = UTXO(self.funding(self.token(6_000, "bob", policy)), 0)
            draft, previous = self.unsigned((left, right), (self.token(10_000, "review", policy),), 0)
            signed = self.replay(self.seal(draft, previous, ("alice", "bob"), policy=policy), previous)
            for txin in signed.inputs[:2]:
                self.assertEqual(parent_push in tuple(script_operations(txin.script)), includes_parent)
            holder_script_sizes.append(sum(len(txin.script) for txin in signed.inputs[:2]))
        self.assertGreater(holder_script_sizes[1] - holder_script_sizes[0], len(self.batch.serialize()))


if __name__ == "__main__":
    unittest.main()
