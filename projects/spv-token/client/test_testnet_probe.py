"""Exercise exact-outpoint binding with an unsigned in-memory transaction."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from shared.transaction import Input, Output, Transaction, hash256
from spv_token_cli import main
from testnet_rpc import PROBE_SCHEMA, preflight_checkpoint


PROJECT = Path(__file__).resolve().parents[1]
TX = Transaction((Input(b"\x22" * 32, 0),), (Output(1, b"\x51"), Output(2, b"\x52")))
TXID = TX.txid_wire()[::-1].hex()
HEIGHT = 10
HEADER = b"\x01\x00\x00\x00" + bytes(32) + TX.txid_wire() + bytes(12)
PIN = {"network": "testnet", "height": HEIGHT, "block_hash": hash256(HEADER)[::-1].hex()}
PROBE = {"schema": PROBE_SCHEMA, "txid": TXID, "raw": TX.serialize().hex(), "header": HEADER.hex(),
         "height": HEIGHT, "index": 0, "leaf_count": 1, "siblings": []}


class TestnetProbeOutpointTests(TestCase):
    def cli(self, args, *, include_probe=True):
        with TemporaryDirectory() as tmp:
            checkpoint, probe = Path(tmp) / "checkpoint.json", Path(tmp) / "probe.json"
            checkpoint.write_text(json.dumps(PIN))
            probe.write_text(json.dumps(PROBE))
            cmd = ["spv-token", "testnet-preflight", "--checkpoint", str(checkpoint)]
            if include_probe:
                cmd += ["--probe", str(probe)]
            out, err = StringIO(), StringIO()
            with (patch.object(sys, "argv", cmd + args), redirect_stdout(out), redirect_stderr(err),
                  patch("testnet_rpc.preflight_report", side_effect=AssertionError("node is outside the test"))):
                status = main(PROJECT)
        return status, out.getvalue(), err.getvalue()

    def test_offline_cli_binds_selected_original_output(self):
        status, out, err = self.cli(["--outpoint", f"{TXID}:1"])
        self.assertEqual((status, err), (0, ""))
        result = json.loads(out)
        self.assertEqual(result["inclusion"], "verified")
        self.assertIsNone(result["confirmations"])
        self.assertEqual(result["current_spend"], "unknown")
        self.assertEqual(result["probe"], {
            "txid": TXID, "height": HEIGHT, "block_hash": PIN["block_hash"], "index": 0,
            "outpoint": f"{TXID}:1", "satoshis": 2, "output_sha256": sha256(TX.outputs[1].serialize()).hexdigest(),
        })

    def test_default_remains_a_transaction_only_result(self):
        status, out, err = self.cli([])
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(json.loads(out)["probe"],
                         {"txid": TXID, "height": HEIGHT, "block_hash": PIN["block_hash"], "index": 0})

    def test_rejects_other_transactions_and_absent_outputs(self):
        for outpoint, diagnostic in (("11" * 32 + ":1", "different transaction"),
                                     (f"{TXID}:2", "does not contain the selected output")):
            with self.subTest(outpoint=outpoint):
                status, out, err = self.cli(["--outpoint", outpoint])
                self.assertEqual((status, out), (1, ""))
                self.assertIn(diagnostic, err)

    def test_output_selection_cannot_substitute_for_merkle_inclusion(self):
        other_header = HEADER[:36] + bytes(32) + HEADER[68:]
        checkpoint = {**PIN, "block_hash": hash256(other_header)[::-1].hex()}
        with self.assertRaisesRegex(ValueError, "invalid transaction Merkle inclusion"):
            preflight_checkpoint(checkpoint, {**PROBE, "header": other_header.hex()}, outpoint=f"{TXID}:1")

    def test_outpoint_option_rejects_node_or_missing_probe_before_dispatch(self):
        status, out, err = self.cli(["--rpc-url", "unused", "--cookie", "unused", "--outpoint", f"{TXID}:1"])
        self.assertEqual((status, out), (1, ""))
        self.assertIn("--outpoint requires a local checkpoint and probe", err)
        status, out, err = self.cli(["--outpoint", f"{TXID}:1"], include_probe=False)
        self.assertEqual((status, out), (1, ""))
        self.assertIn("--outpoint requires a local checkpoint and probe", err)
