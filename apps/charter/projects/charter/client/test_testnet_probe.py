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
from testnet_rpc import PROBE_SCHEMA, TSC_SNAPSHOT_SCHEMA, preflight_checkpoint


PROJECT = Path(__file__).resolve().parents[1]
TX = Transaction((Input(b"\x22" * 32, 0),), (Output(1, b"\x51"), Output(2, b"\x52")))
TXID = TX.txid_wire()[::-1].hex()
HEIGHT = 10
HEADER = b"\x01\x00\x00\x00" + bytes(32) + TX.txid_wire() + bytes(12)
PIN = {"network": "testnet", "height": HEIGHT, "block_hash": hash256(HEADER)[::-1].hex()}
PROBE = {"schema": PROBE_SCHEMA, "txid": TXID, "raw": TX.serialize().hex(), "header": HEADER.hex(),
         "height": HEIGHT, "index": 0, "leaf_count": 1, "siblings": []}


LEFT_BRANCH = hash256(b"\x13" * 32 + b"\x37" * 32)
TSC_ROOT = hash256(LEFT_BRANCH + hash256(TX.txid_wire() * 2))
TSC_HEADER = HEADER[:36] + TSC_ROOT + HEADER[68:]
TSC_PIN = {**PIN, "block_hash": hash256(TSC_HEADER)[::-1].hex()}
TSC = {"schema": TSC_SNAPSHOT_SCHEMA, "network": "testnet", "height": HEIGHT, "header": TSC_HEADER.hex(),
       "raw": TX.serialize().hex(), "leaf_count": 3,
       "proof": {"targetType": "hash", "target": TSC_PIN["block_hash"], "txOrId": TXID, "index": 2,
                 "nodes": ["*", LEFT_BRANCH[::-1].hex()]}}


class TestnetProbeOutpointTests(TestCase):
    def cli(self, args, *, pin=PIN, snapshot=PROBE, include_probe=True):
        with TemporaryDirectory() as tmp:
            checkpoint, probe = Path(tmp) / "checkpoint.json", Path(tmp) / "probe.json"
            checkpoint.write_text(json.dumps(pin))
            probe.write_text(json.dumps(snapshot))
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

    def test_offline_cli_verifies_the_archived_chronicle_coinbase(self):
        fixture = PROJECT / "fixtures/testnet-preflight"
        checkpoint = json.loads((fixture / "chronicle-checkpoint.json").read_text(encoding="utf-8"))
        probe = json.loads((fixture / "chronicle-coinbase.json").read_text(encoding="utf-8"))
        txid = "6982aca1a5eb4172b5a5b34e07c3a76500e333c103d9c1778a90ad072c5cfba5"
        outpoint = f"{txid}:0"
        status, out, err = self.cli(["--outpoint", outpoint], pin=checkpoint, snapshot=probe)
        self.assertEqual((status, err), (0, ""))
        result = json.loads(out)
        self.assertEqual(result["inclusion"], "verified")
        self.assertIsNone(result["confirmations"])
        self.assertEqual(result["current_spend"], "unknown")
        self.assertEqual(result["probe"], {
            "txid": txid, "height": 1713168, "index": 0, "outpoint": outpoint, "satoshis": 19531250,
            "block_hash": "00000000046e321cb1aa6941a7cdc2a97ca65d0caa19e7302df68d1045bd5435",
            "output_sha256": "368a6963006e01e3111f50b7b221d7fa9d86715c1b17e8e7a22869888b2587cd",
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


    def test_saved_tsc_matches_the_equivalent_probe_for_an_exact_output(self):
        normalized = {**PROBE, "header": TSC_HEADER.hex(), "leaf_count": 3, "index": 2,
                      "siblings": [TX.txid_wire().hex(), LEFT_BRANCH.hex()]}
        option = ["--outpoint", f"{TXID}:1"]
        standard = self.cli(option, pin=TSC_PIN, snapshot=normalized)
        saved_tsc = self.cli(option, pin=TSC_PIN, snapshot=TSC)
        self.assertEqual(saved_tsc, standard)
        status, out, err = saved_tsc
        self.assertEqual((status, err), (0, ""))
        result = json.loads(out)
        self.assertEqual(result["inclusion"], "verified")
        self.assertEqual(result["probe"]["output_sha256"], sha256(TX.outputs[1].serialize()).hexdigest())
        self.assertIsNone(result["confirmations"])
        self.assertEqual(result["current_spend"], "unknown")

    def test_saved_tsc_rejects_wrong_network_or_height(self):
        for overrides in ({"network": "mainnet"}, {"height": HEIGHT + 1}):
            with self.subTest(overrides=overrides), self.assertRaisesRegex(ValueError, "at the selected height"):
                preflight_checkpoint(TSC_PIN, {**TSC, **overrides})
        with self.assertRaisesRegex(ValueError, "pinned testnet checkpoint"):
            preflight_checkpoint(PIN, TSC)

    def test_saved_tsc_checks_claimed_transaction_target_and_merkle_nodes(self):
        mismatches = (({"target": "11" * 32}, "different transaction or block"),
                      ({"txOrId": "11" * 32}, "different transaction or block"),
                      ({"nodes": ["*", "*"]}, "unexpected duplicate-last marker"),
                      ({"nodes": ["*", "13" * 32]}, "invalid transaction Merkle inclusion"))
        for overrides, error in mismatches:
            with self.subTest(overrides=overrides), self.assertRaisesRegex(ValueError, error):
                preflight_checkpoint(TSC_PIN, {**TSC, "proof": {**TSC["proof"], **overrides}})

    def test_saved_tsc_refuses_rpc_options_before_dispatch(self):
        status, out, err = self.cli(["--rpc-url", "unused", "--cookie", "unused"],
                                    pin=TSC_PIN, snapshot=TSC)
        self.assertEqual((status, out), (1, ""))
        self.assertIn("saved TSC snapshots require a local checkpoint without RPC options", err)
