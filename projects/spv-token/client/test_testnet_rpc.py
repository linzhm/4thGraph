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
from shared.transaction import Input, Output, Transaction, hash256
from spv_token_cli import receive
from test_spv_payment import GENESIS, child_header
from testnet_rpc import AdoptedTestnetHeaders, PROBE_SCHEMA, TestnetNode, export_probe, preflight_checkpoint, preflight_report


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


class ReceiptRPC(FixtureRPC):
    def __init__(self, header, tx, *, leaf_count, index, nodes):
        super().__init__([GENESIS.hex(), header.hex()], tx)
        self.metadata = {"hash": self.tip, "height": 1, "merkleroot": header[36:68][::-1].hex(), "num_tx": leaf_count}
        self.proof = {"txOrId": tx.txid(), "target": self.tip, "index": index, "nodes": nodes}

    def open(self, request, *, timeout):
        payload = json.loads(request.data)
        method, params = payload["method"], payload["params"]
        raw = self.transaction.serialize().hex()
        if method == "getrawtransaction":
            if params[0] != self.transaction.txid():
                raise AssertionError("unexpected raw transaction")
            result = {"hex": raw, "blockhash": self.tip} if params[1] else raw
        elif method == "getblockheader" and params[1] is True:
            if params[0] != self.tip:
                raise AssertionError("unexpected block metadata request")
            result = self.metadata
        elif method == "getmerkleproof2":
            if params != [self.tip, self.transaction.txid(), False, "hash", "json"]:
                raise AssertionError("proof request must select the exact block and txid")
            result = self.proof
        else:
            return super().open(request, timeout=timeout)
        self.methods.append(method)
        return StringIO(json.dumps({"result": result, "error": None}))

class TestnetReceiptTests(unittest.TestCase):
    def test_archived_script_probe_pins_parents_and_checks_fees_without_submitting(self):
        parent = Transaction((Input(b"p" * 32, 0),), (Output(10_000, b"\x51"),))
        tx = Transaction((Input(parent.txid_wire(), 0),), (Output(9_900, b"\x51"),))
        rpc = FixtureRPC([GENESIS.hex()], tx)
        open_rpc = rpc.open
        skip_script = False

        def open_probe(request, *, timeout):
            payload = json.loads(request.data)
            method, params = payload["method"], payload["params"]
            if method == "getmempoolinfo":
                result = {"mempoolminfee": 0.000005}
            elif method == "getsettings":
                result = {"minminingtxfee": 0.000030, "maxstdtxvalidationduration": 3}
            elif method == "verifyscript":
                self.assertEqual(params, [[{"tx": tx.serialize().hex(), "n": 0, "flags": 7, "reportflags": True,
                                            "txo": {"lock": "51", "value": 10_000}}], False, 5000])
                result = [{"result": "skipped"}] if skip_script else [{"result": "ok", "flags": 7}]
            else:
                return open_rpc(request, timeout=timeout)
            rpc.methods.append(method)
            return StringIO(json.dumps({"result": result, "error": None}))

        rpc.open = open_probe
        pin = {"network": "testnet", "height": 0, "block_hash": rpc.tip}
        row = {"name": "payment", "txid": tx.txid(), "signed_transaction": tx.serialize().hex(),
               "parents": [parent.serialize().hex()], "flags": [7]}
        probe = {"schema": "spv-token.testnet-script-probe/1", "scope": "isolated-regtest-node-admission",
                 "profile_sha256": "ab" * 32, "transactions": [row]}
        with tempfile.TemporaryDirectory() as directory, patch("testnet_rpc.build_opener", return_value=rpc):
            cookie = Path(directory) / "cookie"
            cookie.write_text("synthetic:fixture")
            report = preflight_report("http://127.0.0.1:1", cookie, pin, script_probe=probe)
            self.assertEqual(report["node_policy"]["script_limits"]["standard_validation_timeout_ms"], 3)
            check, = report["script_probe"]["transactions"]
            self.assertEqual(check["node_script"], "verified")
            self.assertTrue(check["meets_sampled_relay_floor"])
            self.assertFalse(check["meets_sampled_mining_floor"])
            self.assertEqual(report["script_probe"]["funding"], "unchecked")
            self.assertEqual(report["script_probe"]["submission"], "unchecked")
            skip_script = True
            skipped = preflight_report("http://127.0.0.1:1", cookie, pin, script_probe=probe)
            self.assertEqual(skipped["script_probe"]["transactions"][0]["node_script"], "timeout")
            row["parents"] = [tx.serialize().hex()]
            with self.assertRaisesRegex(ValueError, "exact distinct archived parent outpoints"):
                preflight_report("http://127.0.0.1:1", cookie, pin, script_probe=probe)
        self.assertEqual(rpc.methods.count("verifyscript"), 2)
        self.assertNotIn("gettxout", rpc.methods)
        self.assertNotIn("sendrawtransaction", rpc.methods)

    def test_export_detects_duplicate_last_and_accepts_seeded_transaction_bytes(self):
        tx = Transaction((Input(b"u" * 32, 0),), (Output(777, b"\x51"),))
        txid = tx.txid_wire()
        pair = hash256(b"a" * 32 + b"b" * 32)
        header = child_header(GENESIS, hash256(pair + hash256(txid + txid)))
        rpc = ReceiptRPC(header, tx, leaf_count=3, index=2, nodes=["*", pair[::-1].hex()])
        pin = {"network": "testnet", "height": 0, "block_hash": next(iter(rpc.headers))}
        with tempfile.TemporaryDirectory() as directory, patch("testnet_rpc.build_opener", return_value=rpc):
            cookie = Path(directory) / "cookie"
            cookie.write_text("synthetic:fixture")
            node = TestnetNode("http://127.0.0.1:1", cookie, pin)
            receipt = export_probe(node, tx.txid())
            self.assertEqual(receipt["siblings"], [txid.hex(), pair.hex()])
            self.assertEqual(export_probe(node, tx.txid(), height=1, raw=tx.serialize()), receipt)
            self.assertEqual(rpc.methods.count("getrawtransaction"), 1)
            with self.assertRaisesRegex(ValueError, "raw transaction bytes"):
                export_probe(node, tx.txid(), height=1, raw=tx.serialize() + b"\0")
            rpc.proof["target"] = "22" * 32
            with self.assertRaisesRegex(ValueError, "different transaction or block"):
                export_probe(node, tx.txid(), height=1, raw=tx.serialize())
            rpc.proof["target"] = rpc.tip
            rpc.proof["index"] = 0
            with self.assertRaisesRegex(ValueError, "unexpected duplicate-last marker"):
                export_probe(node, tx.txid(), height=1, raw=tx.serialize())
            rpc.proof["index"] = 2
            rpc.proof["nodes"] = ["*", "11" * 32]
            with self.assertRaisesRegex(ValueError, "Merkle inclusion"):
                export_probe(node, tx.txid(), height=1, raw=tx.serialize())
            rpc.proof["nodes"] = ["*", pair[::-1].hex()]
            rpc.later_tip = "00" * 32
            with self.assertRaisesRegex(ValueError, "changed tips"):
                export_probe(node, tx.txid(), height=1, raw=tx.serialize())
        self.assertNotIn("sendrawtransaction", rpc.methods)

    def test_export_a_single_transaction_block_without_a_branch_request(self):
        tx = Transaction((Input(b"u" * 32, 0),), (Output(777, b"\x51"),))
        rpc = ReceiptRPC(child_header(GENESIS, tx.txid_wire()), tx, leaf_count=1, index=0, nodes=[])
        pin = {"network": "testnet", "height": 0, "block_hash": next(iter(rpc.headers))}
        with tempfile.TemporaryDirectory() as directory, patch("testnet_rpc.build_opener", return_value=rpc):
            cookie = Path(directory) / "cookie"
            cookie.write_text("synthetic:fixture")
            node = TestnetNode("http://127.0.0.1:1", cookie, pin)
            receipt = export_probe(node, tx.txid(), height=1)
            self.assertEqual((receipt["index"], receipt["leaf_count"], receipt["siblings"]), (0, 1, []))
        self.assertNotIn("getmerkleproof2", rpc.methods)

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
