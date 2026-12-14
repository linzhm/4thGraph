"""Serialization and Chain-gang checks for the shared offline verifier fixture."""

from importlib.metadata import PackageNotFoundError
import unittest

from fourthgraph.benchmark.verifier_fixture import replay_matrix, replay_request, synthetic_spend
from fourthgraph.bsv.engine import VERIFIER_PIN, VERIFIER_VERSION, chain_metadata
from fourthgraph.bsv.spend_validation import validate_spend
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
        for budget in (0, 16, 252, 253, 65535, 65536):
            with self.subTest(budget=budget):
                parent, candidate = synthetic_spend(b"\x51", max_unlock_bytes=budget)
                spend = candidate.with_script(0, b"\x00" * budget)
                fee = parent.outputs[0].value - spend.outputs[0].value
                # 500 satoshis per 1000 bytes, rounded up.
                self.assertEqual(fee, (len(spend.serialize()) + 1) // 2)

    def test_invalid_fixture_inputs(self):
        for budget in (True, -1, 1.5, 4_000_000):
            with self.subTest(budget=budget), self.assertRaises(ValueError):
                synthetic_spend(b"\x51", max_unlock_bytes=budget)
        for locks, witnesses in (({}, {}), ({1: b"\x51"}, {2: b""})):
            with self.assertRaises(ValueError):
                list(replay_matrix(locks, witnesses, era="Genesis"))
        with self.assertRaises(ValueError):
            replay_request(*synthetic_spend(b"\x51", max_unlock_bytes=0), era="unknown")

    def test_matrix_reuses_each_parent_and_one_fee_budget(self):
        rows = list(replay_matrix({"a": b"\x51", "b": b"\x52"},
                                  {"a": b"\x51", "b": b"\x00" * 253}, era="Chronicle"))
        self.assertEqual([(a, b) for a, b, _ in rows], [("a", "a"), ("a", "b"), ("b", "a"), ("b", "b")])
        self.assertEqual(rows[0][2]["parents"], rows[1][2]["parents"])
        self.assertNotEqual(rows[0][2]["parents"], rows[2][2]["parents"])
        spends = [Transaction.parse(bytes.fromhex(r["transaction_hex"])) for _, _, r in rows]
        self.assertEqual(len({s.outputs[0].value for s in spends}), 1)
        self.assertEqual({r["activation_height"] for _, _, r in rows}, {119})


class ChainGangFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            engine = chain_metadata()
        except PackageNotFoundError:
            engine = None
        if engine != {"commit": VERIFIER_PIN, "version": VERIFIER_VERSION}:
            raise unittest.SkipTest("install tools/requirements-verifier-replay.txt")

    def test_matching_and_crossed_statements_in_both_eras(self):
        # OP_1 / OP_2 followed by OP_NUMEQUALVERIFY OP_TRUE.
        values = {1: b"\x51", 2: b"\x52"}
        locks = {key: value + b"\x9d\x51" for key, value in values.items()}
        for era in ("Genesis", "Chronicle"):
            for a, b, request in replay_matrix(locks, values, era=era):
                with self.subTest(era=era, statement=a, witness=b):
                    receipt = validate_spend(request, verifier_fixture=True)
                    self.assertEqual(receipt["status"], "accepted" if a == b else "rejected")
                    self.assertEqual(receipt["engine"]["commit"], VERIFIER_PIN)
                    if a != b:
                        self.assertTrue(receipt["diagnostic"].startswith("Error evaluating the script"))

    def test_same_transaction_uses_creation_era(self):
        # OP_1 OP_2MUL OP_2 OP_NUMEQUAL
        pair = synthetic_spend(bytes.fromhex("518d529c"), max_unlock_bytes=0)
        request = replay_request(*pair, era="Chronicle")
        for activation, expected in ((119, "accepted"), (121, "rejected"), (200, "rejected")):
            with self.subTest(activation=activation):
                result = validate_spend({**request, "activation_height": activation}, verifier_fixture=True)
                self.assertEqual(result["status"], expected, result)
