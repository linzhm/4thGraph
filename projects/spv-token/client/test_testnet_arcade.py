"""Offline Arcade envelope, identity, and observation checks."""

from hashlib import sha256
from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request

from shared.transaction import Input, Output, Transaction, hash256
from testnet_arcade import ENDPOINT, extended_transaction, policy, public_get, replay_fixture, status, submit_fixture


def response(code, **body):
    return code, json.dumps(body).encode("ascii")


class TestArcade(unittest.TestCase):
    def setUp(self):
        self.parent = Transaction((Input(bytes(32), 0),), (Output(1, b"\x00"), Output(2, b"\x00\x00")))
        self.tx = Transaction((Input(self.parent.txid_wire(), 1), Input(self.parent.txid_wire(), 0)),
                              (Output(0, b"\x6a"),))
        self.raw = self.tx.serialize()
        self.parents = (self.parent.serialize(),)
        self.txid = hash256(self.raw)[::-1].hex()

    def test_post_matches_ef_and_uses_standard_txid(self):
        sent = Mock(return_value=response(202, txid=self.txid, txStatus="RECEIVED"))
        result = submit_fixture(self.raw, self.parents, sent)
        request, = sent.call_args.args
        expected = (self.raw[:4] + bytes.fromhex("0000000000ef02")
                    + self.tx.inputs[0].serialize() + bytes.fromhex("0200000000000000020000")
                    + self.tx.inputs[1].serialize() + bytes.fromhex("01000000000000000100")
                    + bytes.fromhex("010000000000000000016a00000000"))
        self.assertEqual(request.full_url, ENDPOINT + "/tx")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Content-type"), "application/octet-stream")
        self.assertEqual(request.data, expected)
        self.assertNotEqual(hash256(expected)[::-1].hex(), self.txid)
        self.assertEqual((result["txid"], result["outcome"], result["transport"]),
                         (self.txid, "acknowledged", "offline-fixture"))

    def test_source_output_required_before_post(self):
        sent = Mock()
        with self.assertRaisesRegex(ValueError, "missing Arcade source output"):
            submit_fixture(self.raw, (), sent)
        sent.assert_not_called()

    def test_status_and_submission_require_matching_txid(self):
        def wrong(code):
            return Mock(return_value=response(code, txid="11" * 32, txStatus="RECEIVED"))

        with self.assertRaisesRegex(ValueError, "response txid"):
            submit_fixture(self.raw, self.parents, wrong(202))
        with self.assertRaisesRegex(ValueError, "response txid"):
            status(self.txid, wrong(200))
        with self.assertRaisesRegex(ValueError, "response txid"):
            submit_fixture(self.raw, self.parents, wrong(400))

    def test_broadcaster_status_is_separate_from_chain_evidence(self):
        send = Mock(return_value=response(200, txid=self.txid, txStatus="MINED", blockHeight=15))
        result = status(self.txid, send)
        request, = send.call_args.args
        self.assertEqual((request.get_method(), request.full_url, request.data),
                         ("GET", ENDPOINT + f"/tx/{self.txid}", None))
        self.assertEqual((result["outcome"], result["evidence"]), ("reported", "broadcaster-only"))
        self.assertNotIn("confirmations", result)
        self.assertNotIn("current_spend", result)
        self.assertEqual(status(self.txid, Mock(return_value=response(404, error="not found")))["outcome"], "not_found")
        self.assertEqual(submit_fixture(self.raw, self.parents, Mock(return_value=response(
            400, txid=self.txid, status=461, error="fixture rejection")))["outcome"], "submission_error")

    def test_policy_get_preserves_units_and_rejects_bad_policy(self):
        settings = {"miningFee": {"satoshis": 1, "bytes": 1000}, "standardFormatSupported": False}
        send = Mock(return_value=response(200, policy=settings))
        self.assertEqual(policy(send)["arcade_response"]["policy"], settings)
        request, = send.call_args.args
        self.assertEqual((request.get_method(), request.full_url), ("GET", ENDPOINT + "/policy"))
        with self.assertRaisesRegex(ValueError, "invalid Arcade policy"):
            policy(Mock(return_value=response(200, policy={})))

    def test_public_transport_rejects_post_before_opening(self):
        with patch("testnet_arcade.build_opener") as opener:
            with self.assertRaisesRegex(ValueError, "only supports policy and status"):
                submit_fixture(self.raw, self.parents, public_get)
            with self.assertRaisesRegex(ValueError, "only supports policy and status"):
                public_get(Request("https://arcade-v2-ttn-us-1.bsvblockchain.tech/policy"))
            opener.assert_not_called()

    def test_public_policy_get_and_http_error_are_distinct(self):
        settings = {"miningFee": {"satoshis": 1, "bytes": 1000}, "standardFormatSupported": False}
        reply = BytesIO(response(200, policy=settings)[1])
        reply.code = 200
        with patch("testnet_arcade.build_opener") as opener:
            read = opener.return_value.open
            read.return_value = reply
            self.assertEqual(policy()["outcome"], "reported")
            request, = read.call_args.args
            self.assertEqual((request.get_method(), request.full_url), ("GET", ENDPOINT + "/policy"))
            read.side_effect = HTTPError(ENDPOINT + "/policy", 403, "access denied", {},
                                         BytesIO(response(403, error="access denied")[1]))
            unavailable = policy()
            self.assertEqual((unavailable["outcome"], unavailable["http_status"]), ("unavailable", 403))

    def test_packaged_fixture_uses_no_public_transport(self):
        with patch("testnet_arcade.build_opener") as opener:
            record = replay_fixture()
        opener.assert_not_called()
        self.assertEqual(record["public_post"], "not_run")
        self.assertEqual([row["method"] for row in record["requests"]], ["GET", "POST", "GET"])
        self.assertEqual(record["submission"]["txid"], record["status"]["txid"])
        self.assertEqual(len(record["requests"][1]["sha256"]), len(sha256(b"").hexdigest()))

    def test_ef_encoder_does_not_accept_empty_input(self):
        with self.assertRaisesRegex(ValueError, "requires transaction inputs and outputs"):
            extended_transaction(Transaction((), self.tx.outputs).serialize(), ())


if __name__ == "__main__":
    unittest.main()
