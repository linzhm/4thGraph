"""Synthetic RPC-only coverage of the Poker Testnet chain boundary."""

from dataclasses import replace
from decimal import Decimal
import unittest

from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction
from projects.poker.peer.testnet_chain import (
    ConfirmedSpend, MempoolObservation, SubmittedSpend, TESTNET_GENESIS, TESTNET_GENESIS_ACTIVATION_HEIGHT,
    TestnetChain as Chain, TestnetChainError, TestnetCheckpoint as Checkpoint,
)


CHECKPOINT = Checkpoint(TESTNET_GENESIS_ACTIVATION_HEIGHT, "ab" * 32)
PARENT_HEIGHT = CHECKPOINT.height + 10
TIP_HEIGHT = PARENT_HEIGHT + 1
PARENT_BLOCK = "cd" * 32
SETTLEMENT_BLOCK = "ef" * 32
PARENT = Transaction((Input(bytes(32), 0),), (Output(1000, b"\x51"), Output(2000, b"\x52")))
SETTLEMENT = Transaction((Input(PARENT.txid_wire(), 0), Input(PARENT.txid_wire(), 1)),
                         (Output(1200, b"\x53"), Output(1700, b"\x54"), Output(0, b"\x00\x6a")))


class FakeNode:
    def __init__(self):
        self.responses = {
            ("getblockchaininfo",): {"chain": "test", "blocks": TIP_HEIGHT, "headers": TIP_HEIGHT,
                                    "bestblockhash": SETTLEMENT_BLOCK, "verificationprogress": Decimal("0.99995")},
            ("getblockcount",): TIP_HEIGHT,
            ("getblockhash", 0): TESTNET_GENESIS,
            ("getblockhash", CHECKPOINT.height): CHECKPOINT.hash,
            ("getblockhash", TIP_HEIGHT): SETTLEMENT_BLOCK,
            ("getsettings",): {"maxtxsizepolicy": 10_000_000, "maxscriptsizepolicy": 500_000,
                               "minminingtxfee": Decimal("0.000005")},
            ("getmempoolinfo",): {"mempoolminfee": Decimal("0.000004")},
            ("getnetworkinfo",): {"relayfee": Decimal("0.000006")},
            ("sendrawtransaction", SETTLEMENT.serialize().hex()): SETTLEMENT.txid(),
        }
        self.calls = []
        self.confirm(PARENT, PARENT_BLOCK, PARENT_HEIGHT)
        self.responses[("getrawtransaction", SETTLEMENT.txid(), 1)] = {
            "txid": SETTLEMENT.txid(), "hex": SETTLEMENT.serialize().hex(), "confirmations": 0,
        }
        for index, item in enumerate(PARENT.outputs):
            self.responses[("gettxout", PARENT.txid(), index, True)] = {
                "confirmations": 2, "value": Decimal(item.value).scaleb(-8),
                "scriptPubKey": {"hex": item.script.hex()},
            }

    def confirm(self, tx, block_hash, height):
        self.responses[("getrawtransaction", tx.txid(), 1)] = {
            "txid": tx.txid(), "hex": tx.serialize().hex(), "blockhash": block_hash, "confirmations": 1,
        }
        self.responses[("getblock", block_hash, 1)] = {
            "hash": block_hash, "height": height, "confirmations": 1, "tx": [tx.txid()],
        }
        self.responses[("getblockhash", height)] = block_hash

    def __call__(self, method, *params):
        self.calls.append((method, *params))
        result = self.responses[(method, *params)]
        if isinstance(result, Exception):
            raise result
        return result


class PokerTestnetChainTests(unittest.TestCase):
    def setUp(self):
        self.node = FakeNode()
        self.chain = Chain(self.node, CHECKPOINT)

    def assert_no_send(self):
        self.assertFalse(any(method == "sendrawtransaction" for method, *_ in self.node.calls))

    def test_checkpoint_network_round_trip(self):
        self.assertEqual(Checkpoint.from_network(CHECKPOINT.network()), CHECKPOINT)
        for height in (0, -1, True, "70", CHECKPOINT.height - 1, 2**32):
            with self.subTest(height=height), self.assertRaisesRegex(TestnetChainError, "checkpoint"):
                Checkpoint(height, CHECKPOINT.hash)
        for block_hash in (TESTNET_GENESIS, "0" * 64, "AB" * 32):
            with self.subTest(block_hash=block_hash), self.assertRaisesRegex(TestnetChainError, "checkpoint"):
                Checkpoint(CHECKPOINT.height, block_hash)
        for node_network in ("main", "regtest", "testnet"):
            with self.subTest(chain=node_network), self.assertRaisesRegex(TestnetChainError, "on Testnet"):
                self.node.responses[("getblockchaininfo",)] = {"chain": node_network}
                Chain(self.node, CHECKPOINT)

    def test_genesis_and_checkpoint_are_both_verified(self):
        for height, reason in ((0, "genesis"), (CHECKPOINT.height, "checkpoint")):
            node = FakeNode()
            with self.subTest(height=height), self.assertRaisesRegex(TestnetChainError, reason):
                node.responses[("getblockhash", height)] = "ff" * 32
                Chain(node, CHECKPOINT)

    def test_unspent_proves_actual_parent_output_and_height(self):
        point = Outpoint(PARENT.txid_wire(), 1)
        coin = self.chain.unspent(point)
        self.assertEqual(coin.outpoint, point)
        self.assertEqual(coin.output, PARENT.outputs[1])
        self.assertEqual(coin.parent, ConfirmedSpend(PARENT.txid(), PARENT, PARENT_BLOCK, PARENT_HEIGHT))
        self.assertIn(("gettxout", PARENT.txid(), 1, True), self.node.calls)

    def test_script_context_uses_current_height_and_exact_parents(self):
        context = self.chain.script_context(SETTLEMENT, (PARENT,), 60)
        self.assertEqual(context, {"parents": ((PARENT, PARENT_HEIGHT),),
                                   "spend_height": TIP_HEIGHT + 1, "activation_height": 60})
        with self.assertRaisesRegex(TestnetChainError, "supplied parents"):
            self.chain.script_context(SETTLEMENT, (SETTLEMENT,), 60)
        with self.assertRaisesRegex(TestnetChainError, "activation height"):
            self.chain.script_context(SETTLEMENT, (PARENT,), 0)
        self.node.responses[("getblockcount",)] = PARENT_HEIGHT - 1
        with self.assertRaisesRegex(TestnetChainError, "tip height"):
            self.chain.script_context(SETTLEMENT, (PARENT,), 60)
        self.assert_no_send()

    def test_submission_remains_pending_until_active_inclusion(self):
        receipt = self.chain.submit(SETTLEMENT)
        self.assertEqual(receipt, SubmittedSpend(SETTLEMENT.txid()))
        self.assertEqual(self.node.calls.count(("getrawtransaction", PARENT.txid(), 1)), 1)
        with self.assertRaisesRegex(TestnetChainError, "no active confirmation"):
            self.chain.confirm(receipt.txid)
        self.node.confirm(SETTLEMENT, SETTLEMENT_BLOCK, TIP_HEIGHT)
        confirmed = self.chain.confirm_payouts(receipt.txid, SETTLEMENT.outputs)
        self.assertEqual(confirmed, ConfirmedSpend(SETTLEMENT.txid(), SETTLEMENT, SETTLEMENT_BLOCK, TIP_HEIGHT))

    def test_rejects_wrong_raw_parent_id(self):
        self.node.responses[("getrawtransaction", PARENT.txid(), 1)]["hex"] = SETTLEMENT.serialize().hex()
        with self.assertRaisesRegex(TestnetChainError, "raw Testnet transaction ID"):
            self.chain.submit(SETTLEMENT)
        self.assert_no_send()

    def test_rejects_incomplete_fork_or_missing_membership(self):
        expected = (("confirmations", -1, "no active confirmation"), ("tx", [], "absent from its Testnet block"))
        for field, value, reason in expected:
            with self.subTest(field=field), self.assertRaisesRegex(TestnetChainError, reason):
                node = FakeNode()
                node.responses[("getblock", PARENT_BLOCK, 1)][field] = value
                Chain(node, CHECKPOINT).confirm(PARENT.txid())
        self.node.responses[("getblockhash", PARENT_HEIGHT)] = "12" * 32
        with self.assertRaisesRegex(TestnetChainError, "not on the active chain"):
            self.chain.confirm(PARENT.txid())

    def test_missing_or_mismatching_output_does_not_broadcast(self):
        key = ("gettxout", PARENT.txid(), 1, True)
        row = self.node.responses[key]
        replacements = (
            (None, "spent or unconfirmed"),
            ({**row, "confirmations": 0}, "spent or unconfirmed"),
            ({**row, "value": "0.00001999"}, "differs from"),
            ({**row, "value": "0.00002000" + "0" * 35 + "1"}, "invalid Testnet output amount"),
            ({**row, "scriptPubKey": {"hex": "51"}}, "differs from"),
        )
        for bad, reason in replacements:
            with self.subTest(output=bad), self.assertRaisesRegex(TestnetChainError, reason):
                self.node.responses[key] = bad
                self.chain.submit(SETTLEMENT)
        self.assert_no_send()

    def test_wrong_vout_and_duplicate_spend_are_rejected(self):
        with self.assertRaisesRegex(TestnetChainError, "does not contain"):
            self.chain.unspent(Outpoint(PARENT.txid_wire(), 2))
        with self.assertRaisesRegex(TestnetChainError, "duplicated"):
            self.chain.submit(replace(SETTLEMENT, inputs=(SETTLEMENT.inputs[0],) * 2))
        self.assert_no_send()

    def test_observes_rpc_identity_changes_before_broadcast(self):
        self.node.responses[("getblockhash", CHECKPOINT.height)] = "25" * 32
        with self.assertRaisesRegex(TestnetChainError, "checkpoint"):
            self.chain.submit(SETTLEMENT)
        self.assert_no_send()

    def test_submission_requires_matching_id_and_does_not_retry(self):
        key = ("sendrawtransaction", SETTLEMENT.serialize().hex())
        self.node.responses[key] = "ff" * 32
        with self.assertRaisesRegex(TestnetChainError, "submitted transaction ID"):
            self.chain.submit(SETTLEMENT)
        self.node.responses[key] = TimeoutError("unknown submission outcome")
        self.node.calls.clear()
        with self.assertRaises(TimeoutError):
            self.chain.submit(SETTLEMENT)
        self.assertEqual(self.node.calls.count(key), 1)

    def test_settlement_checks_exact_order_amount_script_and_commitment(self):
        self.node.confirm(SETTLEMENT, SETTLEMENT_BLOCK, TIP_HEIGHT)
        first, second, commitment = SETTLEMENT.outputs
        for different in ((second, first, commitment), (replace(first, value=first.value + 1), second, commitment),
                          (replace(first, script=b"\x55"), second, commitment), (first, second)):
            with self.subTest(outputs=different), self.assertRaisesRegex(TestnetChainError, "expected payouts"):
                self.chain.confirm_payouts(SETTLEMENT.txid(), different)

    def test_node_status_exposes_observed_policy_and_chain_progress(self):
        status = self.chain.node_status()
        self.assertTrue(status.headers_caught_up)
        self.assertEqual((status.height, status.headers, status.best_block_hash), (TIP_HEIGHT, TIP_HEIGHT, SETTLEMENT_BLOCK))
        self.assertEqual(status.verification_progress, Decimal("0.99995"))
        self.assertEqual((status.max_tx_bytes, status.max_script_bytes), (10_000_000, 500_000))
        self.assertEqual((status.mempool_min_sat_per_kb, status.relay_min_sat_per_kb, status.mining_min_sat_per_kb),
                         (400, 600, 500))
        self.node.responses[("getblockchaininfo",)]["headers"] = TIP_HEIGHT + 1
        self.assertFalse(self.chain.node_status().headers_caught_up)
        with self.assertRaisesRegex(TestnetChainError, "caught up to its headers"):
            self.chain.preflight(SETTLEMENT, expected_fee_sats=100)
        self.assert_no_send()

    def test_preflight_checks_exact_fee_size_and_explicit_progress(self):
        raw = SETTLEMENT.serialize()
        settings = self.node.responses[("getsettings",)]
        settings.update(maxtxsizepolicy=len(raw), maxscriptsizepolicy=2)
        report = self.chain.preflight(SETTLEMENT, expected_fee_sats=100, minimum_verification_progress=Decimal("0.9999"))
        self.assertEqual((report.txid, report.tx_bytes, report.largest_script_bytes), (SETTLEMENT.txid(), len(raw), 2))
        self.assertEqual(report.fee_sats, 100)
        self.assertEqual(report.required_fee_sats, 600 * len(raw) // 1000)
        for expected, reason in ((True, "integer satoshis"), (100.0, "integer satoshis"), (99, "expected amount")):
            with self.subTest(expected=expected), self.assertRaisesRegex(TestnetChainError, reason):
                self.chain.preflight(SETTLEMENT, expected_fee_sats=expected)
        with self.assertRaisesRegex(TestnetChainError, "requested verification progress"):
            self.chain.preflight(SETTLEMENT, expected_fee_sats=100, minimum_verification_progress=Decimal(1))
        settings["maxtxsizepolicy"] = len(raw) - 1
        with self.assertRaisesRegex(TestnetChainError, "size ceiling"):
            self.chain.preflight(SETTLEMENT, expected_fee_sats=100)
        settings.update(maxtxsizepolicy=len(raw), maxscriptsizepolicy=1)
        with self.assertRaisesRegex(TestnetChainError, "script ceiling"):
            self.chain.preflight(SETTLEMENT, expected_fee_sats=100)
        self.assertEqual(SETTLEMENT.serialize(), raw)
        self.assert_no_send()

    def test_preflight_uses_all_standalone_fee_floors(self):
        for call, key in (("getmempoolinfo", "mempoolminfee"), ("getnetworkinfo", "relayfee"),
                          ("getsettings", "minminingtxfee")):
            node = FakeNode()
            node.responses[(call,)][key] = Decimal("0.00002000")
            with self.subTest(rpc=call), self.assertRaisesRegex(TestnetChainError, "fee floor"):
                Chain(node, CHECKPOINT).preflight(SETTLEMENT, expected_fee_sats=100)
        self.node.responses[("getmempoolinfo",)]["mempoolminfee"] = "0"
        self.node.responses[("getnetworkinfo",)]["relayfee"] = "0"
        self.node.responses[("getsettings",)]["minminingtxfee"] = "0.00000001"
        first, *rest = SETTLEMENT.outputs
        one_satoshi = replace(SETTLEMENT, outputs=(replace(first, value=first.value + 99), *rest))
        self.assertEqual(self.chain.preflight(one_satoshi, expected_fee_sats=1).required_fee_sats, 1)
        zero_fee = replace(SETTLEMENT, outputs=(replace(first, value=first.value + 100), *rest))
        with self.assertRaisesRegex(TestnetChainError, "fee floor"):
            self.chain.preflight(zero_fee, expected_fee_sats=0)
        self.assert_no_send()

    def test_preflight_rejects_mismatching_tip_and_missing_rate(self):
        self.node.responses[("getblockcount",)] = TIP_HEIGHT + 1
        with self.assertRaisesRegex(TestnetChainError, "tip changed"):
            self.chain.preflight(SETTLEMENT, expected_fee_sats=100)
        self.node.responses[("getmempoolinfo",)] = {}
        with self.assertRaisesRegex(TestnetChainError, "mempool fee rate"):
            self.chain.node_status()
        self.assert_no_send()

    def test_mempool_is_only_a_local_observation_and_rpc_errors_propagate(self):
        txid = SETTLEMENT.txid()
        raw_size = len(SETTLEMENT.serialize())
        self.node.responses[("getmempoolentry", txid)] = {"size": raw_size, "fee": "0.00000100", "height": TIP_HEIGHT}
        self.assertEqual(self.chain.mempool_entry(txid), MempoolObservation(txid, raw_size, 100))
        with self.assertRaisesRegex(TestnetChainError, "no active confirmation"):
            self.chain.confirm(txid)
        self.node.responses[("getmempoolentry", txid)] = LookupError("Transaction not in mempool")
        with self.assertRaisesRegex(LookupError, "not in mempool"):
            self.chain.mempool_entry(txid)
        self.assert_no_send()


if __name__ == "__main__":
    unittest.main()
