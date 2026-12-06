"""Exercise the Desktop JSON calls and unsigned staging without a live wallet."""

from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
import unittest

from managed_issuance import p2pkh
from shared.transaction import Input, Output, Transaction, hash256, preimage_all
from testnet_desktop import CAPITAL_KEY, ORIGIN, DesktopWallet, fixture, run_demo

PUBLIC = bytes.fromhex("0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")


class DesktopDemoTests(unittest.TestCase):
    def setUp(self):
        self.parent = Transaction((Input(sha256(b"inert desktop transport test").digest(), 0),),
                                  (Output(10_000_000, p2pkh(PUBLIC)),))
        txid = self.parent.txid()
        self.outpoint = f"{txid}:0"
        self.match = {"outpoint": f"{txid}.0", "satoshis": 10_000_000,
                      "lockingScript": self.parent.outputs[0].script.hex(), "spendable": True}
        self.responses = {"getNetwork": {"network": "testnet"}, "isAuthenticated": {"authenticated": True},
                          "getVersion": {"version": "fixture-desktop"}, "listOutputs": {
                              "totalOutputs": 1, "outputs": [self.match]},
                          "getPublicKey": {"publicKey": PUBLIC.hex()}}
        self.calls = []

    def read(self, method, args=None):
        self.calls.append((method, args))
        return self.responses[method]

    def test_loopback_json_substrate_checks_the_exact_output(self):
        received = []
        responses = self.responses

        class WalletStub(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                received.append((self.path, self.headers["Origin"], self.headers["Originator"], data))
                body = json.dumps(responses[self.path[1:]]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with ThreadingHTTPServer(("127.0.0.1", 0), WalletStub) as server:
            worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
            worker.start()
            try:
                wallet = DesktopWallet(server.server_port)
                report = run_demo(wallet.read, self.outpoint, self.parent.serialize())
                with self.assertRaisesRegex(ValueError, "only calls read methods"):
                    wallet.read("createAction")
            finally:
                server.shutdown()
                worker.join()
        self.assertEqual(received, [
            ("/getNetwork", ORIGIN, ORIGIN, {}),
            ("/isAuthenticated", ORIGIN, ORIGIN, {}),
            ("/getVersion", ORIGIN, ORIGIN, {}),
            ("/listOutputs", ORIGIN, ORIGIN, {"basket": "default", "include": "locking scripts",
                                            "limit": 100, "offset": 0}),
        ])
        self.assertEqual(report["funding"]["outpoint"], self.outpoint)
        self.assertEqual(report["funding"]["satoshis"], 10_000_000)
        self.assertIsNone(report["setup"])

    def test_wrong_network_stops_before_wallet_inventory(self):
        self.responses["getNetwork"] = {"network": "mainnet"}
        with self.assertRaisesRegex(ValueError, "switch BSV Desktop"):
            run_demo(self.read, self.outpoint, self.parent.serialize())
        self.assertEqual(self.calls, [("getNetwork", None)])

    def test_locked_wallet_stops_before_wallet_inventory(self):
        self.responses["isAuthenticated"]["authenticated"] = False
        with self.assertRaisesRegex(ValueError, "unlock BSV Desktop"):
            run_demo(self.read, self.outpoint, self.parent.serialize())
        self.assertEqual([method for method, _ in self.calls], ["getNetwork", "isAuthenticated"])

    def test_rejects_a_different_parent_before_connecting(self):
        with self.assertRaisesRegex(ValueError, "parent transaction"):
            run_demo(self.read, f"{'11' * 32}:0", self.parent.serialize())
        self.assertEqual(self.calls, [])

    def test_wallet_lock_or_amount_must_match_parent(self):
        for field, replacement in (("lockingScript", "00"), ("satoshis", 1)):
            with self.subTest(field=field):
                original = self.match[field]
                self.match[field] = replacement
                try:
                    with self.assertRaisesRegex(ValueError, "funding amount or lock differs"):
                        run_demo(self.read, self.outpoint, self.parent.serialize())
                finally:
                    self.match[field] = original

    def test_absent_or_unspendable_wallet_output_stops(self):
        self.responses["listOutputs"] = {"totalOutputs": 0, "outputs": []}
        with self.assertRaisesRegex(ValueError, "absent"):
            run_demo(self.read, self.outpoint, self.parent.serialize())
        self.responses["listOutputs"] = {"totalOutputs": 1, "outputs": [{**self.match, "spendable": False}]}
        with self.assertRaisesRegex(ValueError, "as spendable"):
            run_demo(self.read, self.outpoint, self.parent.serialize())

    def test_finds_target_on_the_next_page(self):
        def paginated(method, args=None):
            if method != "listOutputs":
                return self.read(method, args)
            offsets.append(args["offset"])
            if args["offset"] == 0:
                other = [{"outpoint": f"{'11' * 32}.{i}"} for i in range(100)]
                return {"totalOutputs": 101, "outputs": other}
            return self.responses["listOutputs"]

        offsets = []
        report = run_demo(paginated, self.outpoint, self.parent.serialize())
        self.assertEqual(report["funding"]["outpoint"], self.outpoint)
        self.assertEqual(offsets, [0, 100])

    def test_fixture_stages_funding_and_returns_the_rest_to_the_source_lock(self):
        result = fixture()
        plan = result["setup"]
        tx = Transaction.parse(bytes.fromhex(plan["unsigned_transaction"]))
        budget = plan["budget"]
        self.assertEqual([row["role"] for row in plan["outputs"]], [
            "anchor-capital", "verifier-capital-1", "verifier-capital-2", "verifier-capital-3", "verifier-capital-4",
            "wallet-reserve", "marker",
        ])
        self.assertEqual(tx.outputs[0].value, budget["issuance_anchor_satoshis"] + budget["issuance_anchor_funding_fee_satoshis"])
        self.assertEqual({out.value for out in tx.outputs[1:5]},
                         {budget["companion_satoshis"] + budget["companion_funding_fee_satoshis"]})
        self.assertEqual(tx.outputs[-2].script, bytes.fromhex(result["funding"]["locking_script"]))
        self.assertEqual(sum(out.value for out in tx.outputs) + plan["fee_satoshis"], result["funding"]["satoshis"])
        self.assertEqual(plan["forkid_all_digest"],
                         hash256(preimage_all(tx, 0, result["funding"]["satoshis"], tx.outputs[-2].script)).hex())
        self.assertFalse(tx.inputs[0].script)
        self.assertEqual(plan["desktop_key_request"], CAPITAL_KEY)
        self.assertEqual(result["wallet_methods"][-1], "getPublicKey")
        self.assertEqual((result["transport"], result["signing"], result["broadcast"]),
                         ("offline-fixture", "not_run", "not_run"))


if __name__ == "__main__":
    unittest.main()
