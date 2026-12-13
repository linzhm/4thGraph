"""Offline Arcade evidence and exact preceding-output serialization."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from shared.transaction import Input, Output, Transaction
from spv_token_cli import main
from testnet_arcade import describe_fixture, extended_transaction, policy, status


PROJECT = Path(__file__).resolve().parents[1]


def snapshot(code, **response):
    return {"network": "testnet", "http_status": code, "arcade_response": response}


class ArcadeOfflineTests(TestCase):
    def test_ef_uses_exact_source_outputs_in_input_order_and_standard_txid(self):
        parent = Transaction((Input(bytes(32), 0),), (Output(1, b"\x00"), Output(2, b"\x00\x00")))
        tx = Transaction((Input(parent.txid_wire(), 1), Input(parent.txid_wire(), 0)), (Output(0, b"\x6a"),))
        raw = tx.serialize()
        txid, encoded = extended_transaction(raw, (parent.serialize(),))
        expected = (raw[:4] + bytes.fromhex("0000000000ef02")
                    + tx.inputs[0].serialize() + bytes.fromhex("0200000000000000020000")
                    + tx.inputs[1].serialize() + bytes.fromhex("01000000000000000100")
                    + bytes.fromhex("010000000000000000016a00000000"))
        self.assertEqual(encoded, expected)
        self.assertEqual(txid, tx.txid())
        self.assertNotEqual(sha256(sha256(encoded).digest()).digest()[::-1].hex(), txid)
        with self.assertRaisesRegex(ValueError, "missing Arcade source output"):
            extended_transaction(raw, ())

    def test_policy_preserves_the_fee_denominator_and_format_flag(self):
        settings = {"miningFee": {"satoshis": 1, "bytes": 1000}, "standardFormatSupported": False}
        report = policy(snapshot(200, policy=settings))
        self.assertEqual(report["arcade_response"]["policy"], settings)
        with self.assertRaisesRegex(ValueError, "invalid Arcade policy"):
            policy(snapshot(200, policy={"miningFee": {"satoshis": 1, "bytes": 0}, "standardFormatSupported": False}))
        self.assertEqual(policy(snapshot(403, error="access denied"))["outcome"], "unavailable")
        with self.assertRaisesRegex(ValueError, "Testnet"):
            policy({**snapshot(200, policy=settings), "network": "mainnet"})

    def test_reported_status_checks_txid_and_carries_no_chain_verdict(self):
        txid = "44" * 32
        report = status(txid, snapshot(200, txid=txid, txStatus="MINED", blockHeight=15))
        self.assertEqual((report["outcome"], report["evidence"], report["transport"]),
                         ("reported", "broadcaster-only", "offline-snapshot"))
        self.assertNotIn("confirmations", report)
        self.assertNotIn("current_spend", report)
        self.assertEqual(status(txid, snapshot(404, error="not found"))["outcome"], "not_found")
        with self.assertRaisesRegex(ValueError, "response txid"):
            status(txid, snapshot(200, txid="11" * 32, txStatus="RECEIVED"))

    def test_fixture_cli_returns_only_local_description(self):
        out = StringIO()
        with patch.object(sys, "argv", ["spv-token", "testnet-arcade", "fixture"]), redirect_stdout(out):
            self.assertEqual(main(PROJECT), 0)
        report = json.loads(out.getvalue())
        self.assertEqual(report, describe_fixture())
        self.assertEqual((report["extended_bytes"], report["public_post"]), (77, "not_run"))

    def test_status_cli_reads_saved_response_and_retains_not_found_exit(self):
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "arcade.json"
            file.write_text(json.dumps(snapshot(404, error="not found")))
            argv = ["spv-token", "testnet-arcade", "status", "--txid", "44" * 32, "--snapshot", str(file)]
            with patch.object(sys, "argv", argv), redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
                self.assertEqual(main(PROJECT), 1)
        self.assertEqual(json.loads(out.getvalue())["outcome"], "not_found")
        self.assertEqual(err.getvalue(), "")
