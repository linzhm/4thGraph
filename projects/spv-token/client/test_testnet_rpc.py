"""Check network, exact-output observations and snapshot handling without live funds."""

from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from archive_operations import ArchiveOperations
from lifecycle import parse_policy
from shared.transaction import Transaction, hash256
from spv_token_cli import receive
from testnet_rpc import AdoptedTestnetHeaders, PROBE_SCHEMA, TestnetNode, preflight_checkpoint, preflight_report


PROJECT = Path(__file__).resolve().parents[1]


class FixtureRPC:
    def __init__(self, headers, transaction):
        self.headers = dict((hash256(bytes.fromhex(raw))[::-1].hex(), raw) for raw in headers)
        self.tip = list(self.headers)[-1]
        self.transaction = transaction
        self.network = "test"
        self.methods = []
        self.later_tip = self.tip
        self.observation = True
        self.funding = {}
        self.submissions = []

    def open(self, request, *, timeout):
        payload = json.loads(request.data)
        method, params = payload["method"], payload["params"]
        self.methods.append(method)
        if method == "getblockchaininfo":
            result = {"chain": self.network, "blocks": len(self.headers) - 1, "bestblockhash": self.tip}
        elif method == "getnetworkinfo":
            result = {"subversion": "/Bitcoin SV:1.2.3/"}
        elif method == "getblockhash":
            result = list(self.headers)[params[0]]
        elif method == "getblockheader":
            result = self.headers[params[0]]
        elif method == "getbestblockhash":
            result = self.later_tip
        elif method == "gettxout":
            txid, vout, include_mempool = params
            if not include_mempool:
                raise AssertionError("wrong observed outpoint")
            if txid == self.transaction.txid():
                output = self.transaction.outputs[vout]
                result = {"bestblock": self.tip, "value": output.value / 100_000_000,
                          "scriptPubKey": {"hex": output.script.hex()}} if self.observation else None
            else:
                result = self.funding.get((txid, vout))
        elif method == "sendrawtransaction":
            if params != [self.transaction.serialize().hex()]:
                raise AssertionError("sent different signed bytes")
            self.submissions.append(params[0])
            result = self.transaction.txid()
        elif method == "getrawtransaction":
            result = self.submissions[-1] if self.submissions else ""
        else:
            raise AssertionError(f"unexpected {method} request")
        return StringIO(json.dumps({"result": result, "error": None}))


class TestnetReceiptTests(unittest.TestCase):
    def test_public_checkpoint_probe_without_a_node(self):
        fixture = PROJECT / "fixtures/testnet-preflight"
        checkpoint_path = fixture / "chronicle-checkpoint.json"
        probe_path = fixture / "chronicle-coinbase.json"
        checkpoint, probe = (json.loads(path.read_text()) for path in (checkpoint_path, probe_path))
        cli = [sys.executable, str(PROJECT / "spv-token"), "testnet-preflight", "--checkpoint", str(checkpoint_path)]
        with tempfile.TemporaryDirectory() as directory:
            observed = subprocess.run(cli + ["--probe", str(probe_path)], cwd=directory, capture_output=True, check=True)
        result = json.loads(observed.stdout)
        self.assertEqual(result["inclusion"], "verified")
        self.assertIsNone(result["confirmations"])
        self.assertEqual(result["current_spend"], "unknown")
        self.assertEqual(result["probe"]["txid"], probe["txid"])
        with self.assertRaisesRegex(ValueError, "pinned testnet checkpoint"):
            preflight_checkpoint(dict(checkpoint, block_hash="00" * 32), probe)
        with self.assertRaisesRegex(ValueError, "selected height"):
            preflight_checkpoint(checkpoint, dict(probe, height=probe["height"] - 1))
        with self.assertRaisesRegex(ValueError, "selected txid"):
            preflight_checkpoint(checkpoint, dict(probe, txid="11" * 32))
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            preflight_checkpoint(checkpoint, dict(probe, raw="00" * 64))
        with self.assertRaisesRegex(ValueError, "Merkle"):
            preflight_checkpoint(checkpoint, dict(probe, siblings=["22" * 32]))

    def test_preflight_and_receipt_use_only_a_pinned_node_tip(self):
        path = Path(__file__).resolve().parents[1] / "fixtures/two-slot-lifecycle-regtest"
        archive = ArchiveOperations(path)
        action, request, _, _, _, tx = archive.request("alice-to-bob")
        policy = parse_policy(archive.policy)
        headers, packet, expectation = archive.receipt_inputs("alice-to-bob", action, request, tx, policy.digest)
        packet["network"] = "testnet"
        config = dict(archive.policy, network="testnet")
        rpc = FixtureRPC(headers["headers"], tx)
        checkpoint = {"network": "testnet", "height": 0, "block_hash": next(iter(rpc.headers))}
        with tempfile.TemporaryDirectory() as directory, patch("testnet_rpc.build_opener", return_value=rpc):
            cookie = Path(directory) / "cookie"
            cookie.write_text("synthetic:fixture")
            url = "http://127.0.0.1:1"
            preflight = preflight_report(url, cookie, checkpoint)
            self.assertEqual(preflight["inclusion"], "unchecked")
            height = packet["payment"]["height"]
            probe = {**packet["payment"], "schema": PROBE_SCHEMA, "txid": tx.txid(),
                     "header": headers["headers"][height]}
            observed = preflight_report(url, cookie, checkpoint, probe)
            self.assertEqual(observed["inclusion"], "verified")
            self.assertEqual(observed["probe"]["txid"], tx.txid())
            self.assertEqual(observed["confirmations"], 2)
            node = TestnetNode(url, cookie, checkpoint)
            chain = AdoptedTestnetHeaders(node)
            receipt = receive(config, expectation, chain, packet)
            self.assertEqual(receipt.confirmations, 2)
            self.assertEqual(node.observe(tx, 0), "unspent")
            rpc.observation = False
            self.assertEqual(node.observe(tx, 0), "unknown")
            chain.ensure_snapshot()
            rpc.later_tip = "00" * 32
            with self.assertRaisesRegex(ValueError, "changed tips"):
                chain.ensure_snapshot()
            with self.assertRaisesRegex(ValueError, "changed tips"):
                preflight_report(url, cookie, checkpoint, probe)
            rpc.network = "main"
            with self.assertRaisesRegex(ValueError, "not on testnet"):
                preflight_report(url, cookie, checkpoint)
        self.assertNotIn("sendrawtransaction", rpc.methods)

    def test_submit_checks_funding_and_never_resends_an_already_known_spend(self):
        path = Path(__file__).resolve().parents[1] / "fixtures/two-slot-lifecycle-regtest"
        archive = ArchiveOperations(path)
        action, request, _, _, _, tx = archive.request("alice-to-bob")
        policy = parse_policy(archive.policy)
        headers, _, _ = archive.receipt_inputs("alice-to-bob", action, request, tx, policy.digest)
        rpc = FixtureRPC(headers["headers"], tx)
        checkpoint = {"network": "testnet", "height": 0, "block_hash": next(iter(rpc.headers))}
        for name in ("companion", "verifier"):
            funding = Transaction.parse(bytes.fromhex(request[name]))
            rpc.funding[funding.txid(), 0] = {
                "bestblock": rpc.tip, "scriptPubKey": {"hex": funding.outputs[0].script.hex()},
            }
        signed = {"network": "testnet", "script": "verified", "txid": tx.txid(),
                  "signed_transaction": tx.serialize().hex(), "policy_digest": policy.digest.hex()}
        with tempfile.TemporaryDirectory() as directory, patch("testnet_rpc.build_opener", return_value=rpc):
            cookie = Path(directory) / "cookie"
            cookie.write_text("synthetic:fixture")
            node = TestnetNode("http://127.0.0.1:1", cookie, checkpoint)
            with self.assertRaisesRegex(ValueError, "different|does not match"):
                node.submit(policy, dict(signed, txid="22" * 32))
            funded = rpc.funding[tx.inputs[0].txid[::-1].hex(), 0]
            funded["bestblock"] = "22" * 32
            with self.assertRaisesRegex(ValueError, "funding does not match"):
                node.submit(policy, signed)
            self.assertEqual(rpc.submissions, [])
            funded["bestblock"] = rpc.tip
            self.assertEqual(node.submit(policy, signed)["submission"], "accepted-by-node")
            rpc.funding.clear()
            self.assertEqual(node.submit(policy, signed)["submission"], "already-known")
            self.assertEqual(len(rpc.submissions), 1)
