"""Check CR04 issuance and holder paths using complete-input replay."""

from dataclasses import replace
from hashlib import new, sha256
import unittest

from fourthgraph.benchmark.validation import chain_verdict
from fourthgraph.bsv.native_payments import p2pkh_lock
from projects.coloroot.protocol.spend import UTXO
from fourthgraph.bsv.transaction import Output

from projects.coloroot.protocol.managed import open_managed_token, prepare_issuance, prepare_transfer

from managed_controls import FEE_SATS, PACKET, ManagedFixture


class ManagedLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.fixture = ManagedFixture()
        self.keys = self.fixture.keys.public
        issuer_lock = p2pkh_lock(new("ripemd160", sha256(self.keys["operator"]).digest()).digest())
        self.anchor = UTXO(self.fixture.funding("issuer anchor", Output(17_000, issuer_lock)), 0)
        self.policy = replace(self.fixture.policy, anchor=self.anchor.outpoint)

    def sponsor(self, label):
        return UTXO(self.fixture.funding(label, Output(30_000, self.fixture.sponsor_lock)), 0)

    def issue(self, **changes):
        inputs = {"policy": self.policy, "anchor": self.anchor, "issuer_key": self.keys["operator"],
                  "holder_key": self.keys["alice"], "sponsor": self.sponsor("issue sponsor"),
                  "sponsor_key": self.keys["settle"], "fee_sats": FEE_SATS}
        return prepare_issuance(**{**inputs, **changes}), inputs["sponsor"]

    def transfer(self, label, tokens, outputs, slot):
        sponsor = self.sponsor(label)
        companion = UTXO(self.fixture.batch, slot)
        payment = prepare_transfer(
            policy=self.policy, token_inputs=tokens, token_outputs=outputs, sponsor=sponsor, companion=companion,
            fee_sats=FEE_SATS, sponsor_key=self.keys["settle"], companion_key=self.keys["review"],
        )
        return payment, (*tokens, sponsor, companion)

    def output(self, holder, units, *, frozen=False):
        return self.fixture.token(holder, sats=units, frozen=frozen, policy=self.policy)

    def settle(self, label, tokens, outputs, holders, slot):
        prepared, previous = self.transfer(label, tokens, outputs, slot)
        holder_signatures = tuple(self.fixture.sign(item, holder)
                                  for item, holder in zip(prepared.holder_requests, holders, strict=True))
        approvals = {
            "holder_signatures": holder_signatures,
            "sponsor_signature": self.fixture.sign(prepared.sponsor_request, "settle"),
            "companion_signature": self.fixture.sign(prepared.companion_request, "review"),
            "proof_packet": PACKET, "proof_public_signals": prepared.public_signals,
        }
        signed = prepared.assemble(**approvals)
        self.assertTrue(chain_verdict(signed, tuple(coin.parent for coin in previous)))
        self.assertEqual(tuple((item.txid, item.vout) for item in signed.inputs),
                         tuple((coin.outpoint.txid, coin.vout) for coin in previous))
        self.assertEqual(tuple(item.authorizer for item in prepared.holder_requests),
                         tuple(f"holder-{vin}" for vin in range(len(tokens))))
        self.assertEqual(signed.outputs, (*outputs, Output(29_000, self.fixture.sponsor_lock)))
        return signed, prepared, approvals

    def test_issued_output_can_be_split_transferred_and_merged_by_its_actual_holders(self):
        mint, sponsor = self.issue()
        self.assertEqual((mint.issuer_request.outpoint, mint.sponsor_request.outpoint),
                         (self.anchor.outpoint, sponsor.outpoint))
        issued = mint.assemble(issuer_signature=self.fixture.sign(mint.issuer_request, "operator"),
                               sponsor_signature=self.fixture.sign(mint.sponsor_request, "settle"))
        self.assertTrue(chain_verdict(issued, (self.anchor.parent, sponsor.parent)))
        self.assertEqual(issued.outputs, (self.output("alice", 10_000), Output(7_000, self.anchor.output.script),
                                          Output(29_000, self.fixture.sponsor_lock)))
        full, _, _ = self.settle("full", (UTXO(issued, 0),), (self.output("bob", 10_000),), ("alice",), 0)
        split, _, _ = self.settle("split", (UTXO(full, 0),), (self.output("alice", 4_000), self.output("operator", 6_000)),
                                  ("bob",), 1)
        left, _, _ = self.settle("left", (UTXO(split, 0),), (self.output("bob", 4_000),), ("alice",), 2)
        right, _, _ = self.settle("right", (UTXO(split, 1),), (self.output("alice", 6_000),), ("operator",), 3)
        self.assertNotEqual(left.txid_wire(), right.txid_wire())
        merged, pending, approvals = self.settle("merge", (UTXO(left, 0), UTXO(right, 0)),
                                                  (self.output("operator", 10_000),), ("bob", "alice"), 4)
        self.assertEqual(open_managed_token(merged.outputs[0], self.policy).sats, 10_000)
        with self.assertRaisesRegex(ValueError, "holder-0 vin 0"):
            pending.assemble(**{**approvals, "holder_signatures": approvals["holder_signatures"][::-1]})

    def test_host_rejects_wrong_issue_authority_and_invalid_transfer_state(self):
        impostor = UTXO(self.fixture.funding("another anchor", self.anchor.output), 0)
        with self.assertRaisesRegex(ValueError, "approved anchor at vin 0"):
            self.issue(anchor=impostor)
        with self.assertRaisesRegex(ValueError, "issuer must spend an ordinary P2PKH"):
            self.issue(issuer_key=self.keys["alice"])
        with self.assertRaisesRegex(ValueError, "distinct outpoints"):
            self.issue(sponsor=self.anchor)
        active = UTXO(self.fixture.funding("active", self.output("alice", 4_000)), 0)
        frozen = UTXO(self.fixture.funding("frozen", self.output("alice", 4_000, frozen=True)), 0)
        with self.assertRaisesRegex(ValueError, "active token"):
            self.transfer("frozen spend", (frozen,), (self.output("bob", 4_000),), 0)
        with self.assertRaisesRegex(ValueError, "conserve colored satoshis"):
            self.transfer("inflation", (active,), (self.output("bob", 4_001),), 0)
        with self.assertRaisesRegex(ValueError, "distinct outpoints"):
            self.transfer("duplicate", (active, active), (self.output("bob", 8_000),), 0)


if __name__ == "__main__":
    unittest.main()
