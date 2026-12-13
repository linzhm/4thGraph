"""Replay the compiled ColorRoot covenant against resolved BSV prevouts."""

from dataclasses import replace
from hashlib import new, sha256
import os
import unittest

from fourthgraph.benchmark.validation import Node, chain_verdict
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.native_payments import p2pkh_lock
from fourthgraph.bsv.script import asm, number, push
from projects.coloroot.protocol.spend import UTXO, build_spend, signing_request
from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction
from fourthgraph.replay.workflow import TestKeys

from contract import (
    SIGHASH, SettlementPolicy, decode_token_script, open_token_lock, proof_field_hash,
    token_output, token_signing_request, token_unlock,
)


class NativeSettlementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if chain_metadata()['commit'] != CONTEXT_PIN:
            raise RuntimeError("install the pinned chain-gang engine before replaying the covenant")
        cookie = os.environ.get("REGTEST_COOKIE")
        cls.node = Node(os.environ.get("REGTEST_URL", "http://127.0.0.1:18443"), cookie) if cookie else None

    def setUp(self):
        self.keys = TestKeys()
        self.sponsor_key = self.keys.public["settle"]
        digest = new("ripemd160", sha256(self.sponsor_key).digest()).digest()
        self.sponsor_lock = p2pkh_lock(digest)
        # An isolated synthetic verifier lock tests exact funding selection and
        # CompactSize opening. The integrated demo supplies the SPV proof lock.
        self.proof_lock = asm("OP_0 OP_IF") + push(b"q" * 70_000) + asm("OP_ENDIF OP_DROP OP_1")
        self.anchor = Outpoint(b"a" * 32, 0)
        self.rule = sha256(b"colorroot SAT-valued covenant test").digest()
        self.policy = SettlementPolicy(self.anchor, self.rule, proof_field_hash(self.proof_lock))
        self.ordinal = 0

    def funding(self, output):
        self.ordinal += 1
        marker = sha256(bytes([self.ordinal])).digest()
        return UTXO(Transaction((Input(marker, 0),), (output,)), 0)

    def token(self, sats, holder):
        return token_output(self.policy, self.keys.public[holder], sats)

    def unsigned(self, inputs, outputs):
        previous = (*inputs, self.funding(Output(50_000, self.sponsor_lock)),
                    self.funding(Output(0, self.proof_lock)))
        return build_spend(previous, (*outputs, Output(49_000, self.sponsor_lock))), previous

    def seal(self, unsigned, previous, holders, *, policies=None, override=None, companion_witness=None):
        tx = unsigned
        for vin, holder in enumerate(holders):
            policy = self.policy if policies is None else policies[vin]
            request = token_signing_request(unsigned, vin, previous, policy)
            signature = self.keys.sign(replace(request, authorizer=holder))
            if override is not None:
                request = override(vin, request)
            tx = tx.with_script(vin, token_unlock(request, signature))
        request = signing_request("colorroot-demo-test", unsigned, len(holders),
                                  previous[-2], "settle", self.sponsor_key, SIGHASH, self.sponsor_lock)
        tx = tx.with_script(len(holders), push(self.keys.sign(request) + bytes([SIGHASH])) + push(self.sponsor_key))
        return tx.with_script(len(holders) + 1, number(7) if companion_witness is None else companion_witness)

    def replay(self, tx, previous, expected=True):
        parents = tuple(utxo.parent for utxo in previous)
        self.assertEqual(chain_verdict(tx, parents), expected)
        if self.node is not None:
            self.assertEqual(all(self.node.verdicts(tx, parents, timeout_us=500_000)), expected)
        return tx

    def test_full_split_and_distinct_parent_merge(self):
        issued = self.funding(self.token(10_000, "alice"))
        unsigned, previous = self.unsigned((issued,), (self.token(10_000, "bob"),))
        payment = self.replay(self.seal(unsigned, previous, ("alice",)), previous)
        unsigned, previous = self.unsigned((UTXO(payment, 0),), (self.token(4_000, "alice"), self.token(6_000, "bob")))
        split = self.replay(self.seal(unsigned, previous, ("bob",)), previous)
        unsigned, previous = self.unsigned((UTXO(split, 0),), (self.token(4_000, "review"),))
        left = self.replay(self.seal(unsigned, previous, ("alice",)), previous)
        unsigned, previous = self.unsigned((UTXO(split, 1),), (self.token(6_000, "bob"),))
        right = self.replay(self.seal(unsigned, previous, ("bob",)), previous)
        unsigned, previous = self.unsigned((UTXO(left, 0), UTXO(right, 0)), (self.token(10_000, "alice"),))
        merged = self.replay(self.seal(unsigned, previous, ("review", "bob")), previous)
        proof = self.funding(Output(0, self.proof_lock))
        previous = (UTXO(merged, 0), UTXO(merged, 1), proof)
        unsigned = build_spend(previous, (self.token(10_000, "review"), Output(48_000, self.sponsor_lock)))
        self.replay(self.seal(unsigned, previous, ("alice",)), previous)

    def test_inflation_and_extra_output_fail_with_fresh_signatures(self):
        source = self.funding(self.token(4_000, "alice"))
        for forbidden in ((self.token(4_001, "bob"),), (self.token(4_000, "bob"), self.token(1, "review"))):
            unsigned, previous = self.unsigned((source,), forbidden)
            # Keep total satoshis and fee valid, so amount rejection comes from Script.
            change = unsigned.outputs[-1]
            unsigned = replace(unsigned, outputs=(*unsigned.outputs[:-1], replace(change, value=change.value - 1)))
            self.replay(self.seal(unsigned, previous, ("alice",)), previous, expected=False)

    def test_mismatched_proof_funding_opening_and_missing_witness_fail(self):
        source = self.funding(self.token(4_000, "alice"))
        unsigned, previous = self.unsigned((source,), (self.token(4_000, "bob"),))
        other = self.funding(Output(0, self.proof_lock))

        def substitute(_, request):
            points, partner, sponsor, _, outputs, preimage = request.witness_data
            return replace(request, witness_data=(points, partner, sponsor, other.parent.serialize(), outputs, preimage))

        changed = self.seal(unsigned, previous, ("alice",), override=substitute)
        self.replay(changed, previous, expected=False)
        missing = self.seal(unsigned, previous, ("alice",), companion_witness=b"")
        self.replay(missing, previous, expected=False)

    def test_foreign_issuer_and_substituted_partner_opening_fail(self):
        left = self.funding(self.token(4_000, "alice"))
        right = self.funding(self.token(6_000, "bob"))
        alternate = self.funding(right.output)
        unsigned, previous = self.unsigned((left, right), (self.token(10_000, "review"),))

        def substitute(vin, request):
            if vin:
                return request
            points, _, sponsor, proof, outputs, preimage = request.witness_data
            return replace(request,
                           witness_data=(points, alternate.parent.serialize(), sponsor, proof, outputs, preimage))

        self.replay(self.seal(unsigned, previous, ("alice", "bob"), override=substitute),
                    previous, expected=False)
        foreign = replace(self.policy, anchor=Outpoint(b"f" * 32, 0))
        right = self.funding(token_output(foreign, self.keys.public["bob"], 6_000))
        unsigned, previous = self.unsigned((left, right), (self.token(10_000, "review"),))
        self.replay(self.seal(unsigned, previous, ("alice", "bob"), policies=(self.policy, foreign)),
                    previous, expected=False)

    def test_wrong_holder_and_redirected_sponsor_change_fail(self):
        source = self.funding(self.token(4_000, "alice"))
        unsigned, previous = self.unsigned((source,), (self.token(4_000, "bob"),))
        self.replay(self.seal(unsigned, previous, ("bob",)), previous, expected=False)
        redirect = replace(unsigned.outputs[-1], script=p2pkh_lock(b"unapproved-address!!"))
        changed = replace(unsigned, outputs=(*unsigned.outputs[:-1], redirect))
        self.replay(self.seal(changed, previous, ("alice",)), previous, expected=False)

    def test_full_payment_can_use_sponsor_with_no_change(self):
        token = self.funding(self.token(4_000, "alice"))
        sponsor = self.funding(Output(1_000, self.sponsor_lock))
        proof = self.funding(Output(0, self.proof_lock))
        previous = (token, sponsor, proof)
        unsigned = build_spend(previous, (self.token(4_000, "bob"),))
        self.replay(self.seal(unsigned, previous, ("alice",)), previous)

    def test_amount_is_txout_value_and_holder_opens_from_script(self):
        alice = self.keys.public["alice"]
        low, high = self.token(4_000, "alice"), self.token(6_000, "alice")
        self.assertEqual(low.script, high.script)
        self.assertEqual(decode_token_script(self.policy, low.script), alice)
        self.assertEqual(open_token_lock(self.policy, low).sats, 4_000)
        self.assertEqual(open_token_lock(self.policy, high).sats, 6_000)


if __name__ == "__main__":
    unittest.main()
