"""Test the managed node adapter with exact outpoints and deterministic RPC replies."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from managed_issuance import DeploymentPrepared, p2pkh
from managed_lifecycle import ManagedPrepared
from managed_testnet import live_receipt, submit_managed
from shared.pushtx import PUBLIC
from shared.transaction import Input, Output, Transaction, hash256
from spv_token_cli import main
from test_managed_lifecycle import typed_fixture
from test_spv_payment import GENESIS, child_header
from test_testnet_rpc import FixtureRPC
from testnet_rpc import PROBE_SCHEMA, TestnetNode
from wallet_store import import_coin


def probe(transaction, header, height):
    return {"schema": PROBE_SCHEMA, "raw": transaction.serialize().hex(), "txid": transaction.txid(),
            "header": header.hex(), "height": height, "index": 0, "leaf_count": 1, "siblings": []}


class ManagedRPC(FixtureRPC):
    def __init__(self, headers, transaction):
        super().__init__(headers, transaction)
        self.verdicts = ["ok", "ok"]
        self.mempool_min_fee = 0.00000001

    def open(self, request, *, timeout):
        payload = json.loads(request.data)
        method, params = payload["method"], payload["params"]
        if method == "getmempoolinfo":
            self.methods.append(method)
            return StringIO(json.dumps({"result": {"mempoolminfee": self.mempool_min_fee}, "error": None}))
        if method == "verifyscript":
            self.methods.append(method)
            expected = [{"tx": self.transaction.serialize().hex(), "n": n, "prevblockhash": self.tip, "reportflags": True}
                        for n in range(len(self.transaction.inputs))]
            if params != [expected, False, 5000]:
                raise AssertionError("node Script check must use the observed tip and let the node load both inputs")
            return StringIO(json.dumps({"result": [{"result": name, "flags": 3997710} for name in self.verdicts],
                                        "error": None}))
        return super().open(request, timeout=timeout)


class ManagedTestnetTests(unittest.TestCase):
    def test_wallet_cli_restores_and_prepares_only_when_live_inputs_are_unspent(self):
        config, intent = typed_fixture()
        config["network"] = "testnet"
        token = Transaction.parse(bytes.fromhex(intent.pop("token")["transaction"]))
        verifier = Transaction.parse(bytes.fromhex(intent["verifier"]))
        spend = Transaction((Input(token.txid_wire(), 0),), (Output(1800, b"\x51"),))
        first = child_header(GENESIS, token.txid_wire())
        second = child_header(first, spend.txid_wire())
        rpc = ManagedRPC([GENESIS.hex(), first.hex(), second.hex()], token)
        pin = {"network": "testnet", "height": 0, "block_hash": hash256(GENESIS)[::-1].hex()}
        funding = {"bestblock": rpc.tip, "value": verifier.outputs[0].value / 100_000_000,
                   "scriptPubKey": {"hex": verifier.outputs[0].script.hex()}}
        rpc.funding[verifier.txid(), 0] = funding
        expected = {"outpoint": f"{token.txid()}:0", "kind": "token"}
        verified = {**expected, "profile_sha256": config["profile_sha256"], "frozen": False, "stages": [{"replay_height": 1}]}
        with (TemporaryDirectory() as directory, patch("testnet_rpc.build_opener", return_value=rpc),
              patch("wallet_store.verify_lineage", return_value=verified)):
            root = Path(directory)
            cookie = root / "cookie"
            cookie.write_text("synthetic:fixture")
            for name, result in (("checkpoint", pin), ("receipt", probe(token, first, 1)), ("intent", intent),
                                 ("spending", probe(spend, second, 2))):
                (root / f"{name}.json").write_text(json.dumps(result))
            wallet = root / "wallet.sqlite"
            import_coin(wallet, config, expected, [{"transaction_hex": token.serialize().hex()}])
            options = ["--db", str(wallet), "--outpoint", expected["outpoint"], "--rpc-url", "http://127.0.0.1:1",
                       "--cookie", str(cookie), "--receipt", str(root / "receipt.json"),
                       "--checkpoint", str(root / "checkpoint.json")]

            def invoke(command, *extra, error=None):
                output, stderr = StringIO(), StringIO()
                with (patch.object(sys, "argv", ["spv-token", "wallet", command, *options, *extra]),
                      redirect_stdout(output), redirect_stderr(stderr)):
                    status = main(root)
                if error is not None:
                    self.assertEqual(status, 1)
                    self.assertIn(error, stderr.getvalue())
                    self.assertEqual(output.getvalue(), "")
                    return None
                self.assertEqual(status, 0, stderr.getvalue())
                return json.loads(output.getvalue())

            shown = invoke("show")
            self.assertEqual((shown["inclusion"], shown["current_spend"], shown["confirmations"]), ("verified", "unspent", 2))
            prepare = ("--intent", str(root / "intent.json"))
            transfer = invoke("prepare", *prepare)
            self.assertEqual(transfer["intent"]["token"], {"transaction": token.serialize().hex(), "vout": 0})
            self.assertEqual(transfer["wallet"]["verifier_funding"]["outpoint"], f"{verifier.txid()}:0")
            rpc.funding.clear()
            invoke("prepare", *prepare, error="unspent verifier funding output")
            rpc.funding[verifier.txid(), 0] = funding
            verified["frozen"] = True
            invoke("prepare", *prepare, error="a frozen wallet output")
            verified["frozen"] = False
            rpc.observation = False
            self.assertEqual(invoke("show")["current_spend"], "unknown")
            spending = ("--spending-proof", str(root / "spending.json"))
            self.assertEqual(invoke("show", *spending)["current_spend"], "spent")
            invoke("prepare", *prepare, *spending, error="confirmed, unspent evidence")
            rpc.later_tip = "11" * 32
            invoke("show", error="changed tips")
        self.assertNotIn("sendrawtransaction", rpc.methods)

    def test_deployment_submission_checks_exact_funding_and_approved_outputs(self):
        config, _ = typed_fixture()
        config.pop("anchor")
        profile = {"companion_funding": "signed-p2pkh-v1", "proof_funding_satoshis": 200_000}
        identity = sha256(json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        approved_lock = b"\x51"
        config.update(network="testnet", profile=profile, profile_sha256=identity,
                      issuance={"anchor": {"satoshis": 13_000, "script_sha256": sha256(approved_lock).hexdigest()}})
        capital = Transaction((Input(bytes(32), 1),), (Output(14_000, p2pkh(PUBLIC)),))
        intent = {"destination": "anchor", "owner": PUBLIC.hex(), "fee_satoshis": 1_000,
                  "input": {"transaction": capital.serialize().hex(), "vout": 0}, "output_script": approved_lock.hex()}
        plan = DeploymentPrepared.build(config, "fund", intent)
        tx = plan.transaction.with_script(0, b"\x51")
        artifact = {"network": "testnet", "script": "verified", "policy_digest": identity,
                    "signed_transaction": tx.serialize().hex(), "txid": tx.txid(),
                    "deployment": {"action": "fund", "intent": intent}}
        rpc = ManagedRPC([GENESIS.hex()], tx)
        rpc.verdicts = ["ok"]
        pin = {"network": "testnet", "height": 0, "block_hash": hash256(GENESIS)[::-1].hex()}
        funded = {"bestblock": rpc.tip, "value": 0.00014, "scriptPubKey": {"hex": capital.outputs[0].script.hex()}}
        rpc.funding[capital.txid(), 0] = funded
        with TemporaryDirectory() as directory, patch("testnet_rpc.build_opener", return_value=rpc):
            cookie = Path(directory) / "cookie"
            cookie.write_text("synthetic:fixture")
            node = TestnetNode("http://127.0.0.1:1", cookie, pin)
            checked = submit_managed(node, config, artifact, check_only=True)
            self.assertEqual((checked["node_script"], checked["fee_satoshis"], checked["output_outpoint"]),
                             ("verified", 1000, f"{tx.txid()}:0"))
            self.assertEqual(rpc.submissions, [])
            funded["value"] = 0.00015
            with self.assertRaisesRegex(ValueError, "observed deployment input differs"):
                submit_managed(node, config, artifact, check_only=True)
            changed = Transaction(tx.inputs, (Output(12_999, approved_lock),))
            with self.assertRaisesRegex(ValueError, "approved inputs or outputs"):
                submit_managed(node, config, {**artifact, "txid": changed.txid(),
                                              "signed_transaction": changed.serialize().hex()}, check_only=True)
            with self.assertRaisesRegex(ValueError, "pinned anchor outpoint"):
                submit_managed(node, {**config, "anchor": "01" * 32 + ":0"}, artifact, check_only=True)
            funded["value"] = 0.00014
            self.assertEqual(submit_managed(node, config, artifact)["submission"], "accepted-by-node")
            rpc.funding.clear()
            self.assertEqual(submit_managed(node, config, artifact)["submission"], "already-known")
            self.assertEqual(rpc.submissions, [tx.serialize().hex()])

    def test_exact_live_receipt_and_adopted_spending_proof(self):
        previous = Transaction((Input(bytes(32), 1),), (Output(2000, b"\x51"),))
        payment = Transaction((Input(previous.txid_wire(), 0),), (Output(1900, b"\x51"), Output(50, b"\x51")))
        spend = Transaction((Input(payment.txid_wire(), 0),), (Output(1800, b"\x51"),))
        sibling_spend = Transaction((Input(payment.txid_wire(), 1),), (Output(25, b"\x51"),))
        h1 = child_header(GENESIS, payment.txid_wire())
        h2 = child_header(h1, spend.txid_wire())
        h3 = child_header(h2, sibling_spend.txid_wire())
        receipt = probe(payment, h1, 1)
        request = [{"transaction_hex": receipt["raw"]}]
        config = dict(typed_fixture()[0], network="testnet")
        rpc = ManagedRPC([header.hex() for header in (GENESIS, h1, h2, h3)], payment)
        pin = {"network": "testnet", "height": 0, "block_hash": hash256(GENESIS)[::-1].hex()}
        verified = {"outpoint": payment.txid() + ":0", "stages": [{"replay_height": 1}]}
        with (TemporaryDirectory() as directory, patch("testnet_rpc.build_opener", return_value=rpc),
              patch("managed_testnet.verify_lineage", return_value=verified)):
            cookie = Path(directory) / "cookie"
            cookie.write_text("synthetic:fixture")
            node = TestnetNode("http://127.0.0.1:1", cookie, pin)
            result = live_receipt(node, config, {}, request, receipt)
            self.assertEqual((result["inclusion"], result["confirmations"], result["current_spend"]),
                             ("verified", 3, "unspent"))
            with self.assertRaisesRegex(ValueError, "conflicts"):
                live_receipt(node, config, {}, request, receipt, probe(spend, h2, 2))
            rpc.observation = False
            self.assertEqual(live_receipt(node, config, {}, request, receipt)["current_spend"], "unknown")
            self.assertEqual(live_receipt(node, config, {}, request, receipt, probe(spend, h2, 2))["current_spend"], "spent")
            with self.assertRaisesRegex(ValueError, "exact verified outpoint"):
                live_receipt(node, config, {}, request, receipt, probe(sibling_spend, h3, 3))
            with self.assertRaisesRegex(ValueError, "verified replay height"):
                live_receipt(node, config, {}, request, dict(receipt, height=2))
            with self.assertRaisesRegex(ValueError, "verified lineage transaction"):
                live_receipt(node, config, {}, request, probe(spend, h2, 2))
            rpc.later_tip = "11" * 32
            with self.assertRaisesRegex(ValueError, "changed tips"):
                live_receipt(node, config, {}, request, receipt)
        self.assertEqual(rpc.submissions, [])

    def test_script_precheck_is_read_only_and_submission_uses_node_admission(self):
        config, intent = typed_fixture()
        config.update(network="testnet")
        plan = ManagedPrepared.build(config, "freeze", intent)
        tx = plan.transaction
        artifact = {"network": "testnet", "script": "verified", "policy_digest": config["profile_sha256"],
                    "signed_transaction": tx.serialize().hex(), "txid": tx.txid()}
        rpc = ManagedRPC([GENESIS.hex()], tx)
        pin = {"network": "testnet", "height": 0, "block_hash": hash256(GENESIS)[::-1].hex()}
        for txin, parent in zip(tx.inputs, plan.parents, strict=True):
            prevout = parent.outputs[txin.vout]
            rpc.funding[parent.txid(), txin.vout] = {"bestblock": rpc.tip, "value": prevout.value / 100_000_000,
                                                  "scriptPubKey": {"hex": prevout.script.hex()}}
        with TemporaryDirectory() as directory, patch("testnet_rpc.build_opener", return_value=rpc):
            cookie = Path(directory) / "cookie"
            cookie.write_text("synthetic:fixture")
            node = TestnetNode("http://127.0.0.1:1", cookie, pin)
            checked = submit_managed(node, config, artifact, check_only=True)
            self.assertEqual((checked["node_script"], checked["submission"], checked["fee_satoshis"]),
                             ("verified", "unchecked", 1100))
            self.assertEqual(checked["observed_fee_policy"]["mempool_min_satoshis_per_kb"], 1)
            self.assertTrue(checked["meets_observed_fee_floor"])
            rpc.mempool_min_fee = 1
            insufficient = submit_managed(node, config, artifact, check_only=True)
            self.assertEqual(insufficient["node_script"], "verified")
            self.assertFalse(insufficient["meets_observed_fee_floor"])
            rpc.verdicts = ["ok", "timeout"]
            self.assertEqual(submit_managed(node, config, artifact, check_only=True)["node_script"], "timeout")
            self.assertEqual(rpc.submissions, [])
            self.assertEqual(submit_managed(node, config, artifact)["submission"], "accepted-by-node")
            self.assertEqual(rpc.methods.count("verifyscript"), 3)
            rpc.funding.clear()
            self.assertEqual(submit_managed(node, config, artifact)["submission"], "already-known")
            self.assertEqual(rpc.submissions, [tx.serialize().hex()])
            rpc.submissions.clear()
            with self.assertRaisesRegex(ValueError, "input is unavailable"):
                submit_managed(node, config, artifact, check_only=True)

    def test_signed_funding_checks_the_selected_companion_amount(self):
        config, intent = typed_fixture()
        profile = {"companion_funding": "signed-p2pkh-v1", "proof_funding_satoshis": 200_000}
        identity = sha256(json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        config.update(network="testnet", profile=profile, profile_sha256=identity)
        template = Transaction.parse(bytes.fromhex(intent["verifier"]))
        verifier = Transaction(template.inputs, (Output(200_000, template.outputs[0].script),)).with_script(0, b"\x01\x01")
        plan = ManagedPrepared.build(config, "transfer", {**intent, "verifier": verifier.serialize().hex()})
        self.assertEqual(int.from_bytes(plan.preimages[1][-52:-44], "little"), 200_000)

        tx = plan.transaction
        artifact = {"network": "testnet", "script": "verified", "policy_digest": identity,
                    "signed_transaction": tx.serialize().hex(), "txid": tx.txid()}
        rpc = ManagedRPC([GENESIS.hex()], tx)
        pin = {"network": "testnet", "height": 0, "block_hash": hash256(GENESIS)[::-1].hex()}
        for txin, parent in zip(tx.inputs, plan.parents, strict=True):
            previous = parent.outputs[txin.vout]
            rpc.funding[parent.txid(), txin.vout] = {"bestblock": rpc.tip, "value": previous.value / 100_000_000,
                                                  "scriptPubKey": {"hex": previous.script.hex()}}
        with TemporaryDirectory() as directory, patch("testnet_rpc.build_opener", return_value=rpc):
            cookie = Path(directory) / "cookie"
            cookie.write_text("synthetic:fixture")
            node = TestnetNode("http://127.0.0.1:1", cookie, pin)
            checked = submit_managed(node, config, artifact, check_only=True)
            self.assertEqual(checked["fee_satoshis"], 200_100)
            rpc.funding[verifier.txid(), 0]["value"] = 0.00001
            with self.assertRaisesRegex(ValueError, "pinned verifier Script and value"):
                submit_managed(node, config, artifact, check_only=True)
