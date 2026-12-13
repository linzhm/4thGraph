"""Serialization-only checks for the shared offline verifier fixture."""

import unittest

from fourthgraph.benchmark.verifier_fixture import replay_request, synthetic_spend
from fourthgraph.bsv.transaction import Transaction


class VerifierFixtureTests(unittest.TestCase):
    def test_parent_and_candidate_round_trip_through_replay_schema(self):
        lock = b"\x51"
        parent, candidate = synthetic_spend(lock, max_unlock_bytes=16)
        self.assertEqual(parent.outputs[0].script, lock)
        self.assertEqual(candidate.inputs[0].txid, parent.txid_wire())
        self.assertEqual(candidate.inputs[0].vout, 0)
        self.assertEqual(candidate.inputs[0].script, b"")
        spend = candidate.with_script(0, b"\x00" * 16)
        packet = replay_request(parent, spend)
        self.assertEqual(packet["schema"], "4thgraph.spend-request/1")
        self.assertEqual(Transaction.parse(bytes.fromhex(packet["parents"][0])), parent)
        self.assertEqual(Transaction.parse(bytes.fromhex(packet["transaction_hex"])), spend)
        self.assertEqual((packet["utxo_heights"], packet["spend_height"], packet["activation_height"]),
                         ([120], 121, 200))

    def test_fee_uses_full_budgeted_serialization_at_compactsize_boundary(self):
        for budget in (0, 16, 252, 253):
            with self.subTest(budget=budget):
                parent, candidate = synthetic_spend(b"\x51", max_unlock_bytes=budget)
                spend = candidate.with_script(0, b"\x00" * budget)
                fee = parent.outputs[0].value - spend.outputs[0].value
                # 500 satoshis per 1000 bytes, rounded up.
                self.assertEqual(fee, (len(spend.serialize()) + 1) // 2)
