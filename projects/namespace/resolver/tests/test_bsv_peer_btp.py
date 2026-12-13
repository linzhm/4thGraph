"""Validate canonical peer frames and the actual pinned BTP carrier."""

from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fourthgraph" / "namespace"))

from bsv_btp_message import pack_message
from bsv_peer_btp import (MAX_FRAME_BYTES, MAX_REFERENCE_BYTES, MESSAGE_SCHEMA, decode_frame,
                          encode_frame, open_peer_message, pack_peer_message)
from wasm_session import WasmSession


SCOPE = {"network": "regtest", "namespace": "test-root:0", "rules": "direct", "topic": "pay.mo"}
SENDER = "02" + "11" * 32
RECIPIENT = "03" + "22" * 32
BLOCK = "aa" * 32
EVENT = {"transaction_hex": "abcdef", "block_hash": BLOCK, "position": 0, "siblings": []}
EVENT_BYTES = encode_frame(SCOPE, "event", SENDER, RECIPIENT, EVENT)
NATIVE_EVENT = {"txid": "bb" * 32, "block_hash": BLOCK}
RECEIPT = {"message_id": sha256(EVENT_BYTES).hexdigest(), "event": NATIVE_EVENT}
REFERENCE = {**RECEIPT, "payload_bytes": len(EVENT_BYTES)}


class PeerFrameTests(unittest.TestCase):
    def test_exact_existing_compact_frame_schema(self):
        raw = encode_frame(SCOPE, "event-ref", SENDER, RECIPIENT, REFERENCE)
        legacy = json.dumps({"schema": "yns-peer/1", "scope": SCOPE, "kind": "event-ref",
                             "sender": SENDER, "recipient": RECIPIENT, "body": REFERENCE},
                            sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                            allow_nan=False).encode("ascii")
        self.assertEqual(raw, legacy)
        self.assertEqual(decode_frame(raw, "event-ref")["body"], REFERENCE)
        self.assertEqual(decode_frame(EVENT_BYTES, "event")["body"], EVENT)
        receipt = encode_frame(SCOPE, "admitted", RECIPIENT, SENDER, RECEIPT)
        self.assertEqual(decode_frame(receipt, "admitted")["sender"], RECIPIENT)
        self.assertEqual(decode_frame(receipt, "admitted")["body"], RECEIPT)

    def test_reconfirmation_changes_the_event_digest(self):
        other = encode_frame(SCOPE, "event", SENDER, RECIPIENT, {**EVENT, "block_hash": "ee" * 32})
        self.assertNotEqual(sha256(other).digest(), sha256(EVENT_BYTES).digest())
        self.assertEqual(decode_frame(other)["body"]["transaction_hex"], EVENT["transaction_hex"])

    def test_rejects_invalid_peer_fields_and_bounds(self):
        for body in ({**REFERENCE, "payload_bytes": True}, {**REFERENCE, "payload_bytes": 0},
                     {**REFERENCE, "payload_bytes": MAX_FRAME_BYTES + 1},
                     {**REFERENCE, "message_id": "0" * 65},
                     {**REFERENCE, "event": {**NATIVE_EVENT, "txid": "DD" * 32}}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                encode_frame(SCOPE, "event-ref", SENDER, RECIPIENT, body)
        for body in ({**EVENT, "transaction_hex": "a"}, {**EVENT, "transaction_hex": "DD"},
                     {**EVENT, "position": 2**32}, {**EVENT, "siblings": [BLOCK] * 33},
                     {**EVENT, "siblings": (BLOCK,)}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                encode_frame(SCOPE, "event", SENDER, RECIPIENT, body)
        for scope in ({**SCOPE, "unknown": "test"}, {**SCOPE, "network": "\nregtest"},
                      {**SCOPE, "network": "x" * 129}):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                encode_frame(scope, "event", SENDER, RECIPIENT, EVENT)

    def test_rejects_noncanonical_wrong_kind_and_oversize(self):
        for raw in (bytes(), b" " * (MAX_REFERENCE_BYTES + 1), EVENT_BYTES + b"\n", bytearray(EVENT_BYTES),
                    EVENT_BYTES.replace(b'"position":0', b'"position":0,"position":0')):
            with self.subTest(raw=repr(raw)[:72]), self.assertRaises(ValueError):
                decode_frame(raw, "event")
        with self.assertRaises(ValueError):
            decode_frame(EVENT_BYTES, "event-ref")


@unittest.skipUnless(os.getenv("YNS_TEST_ARCHIVE_NOTICE_WASM") == "1", "enable the pinned BTP WASM test")
class PeerBtpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.wasm = cls.enterClassContext(WasmSession(os.environ["YNS_DIRECT_ZONE_MANIFEST"],
                                                    os.environ["YNS_DIRECT_ZONE_MANIFEST_SHA256"]))

    def test_reference_and_receipt_preserve_exact_bytes(self):
        for kind, body, sender, recipient in (("event-ref", REFERENCE, SENDER, RECIPIENT),
                                              ("admitted", RECEIPT, RECIPIENT, SENDER)):
            raw = encode_frame(SCOPE, kind, sender, recipient, body)
            message = pack_peer_message(self.wasm, raw)
            self.assertEqual(open_peer_message(self.wasm, message), raw)
            self.assertEqual(pack_peer_message(self.wasm, raw), message)
            self.assertEqual(json.loads(message)["schema"], MESSAGE_SCHEMA)

    def test_message_rejects_inline_events_on_encode_and_decode(self):
        with self.assertRaisesRegex(ValueError, "references and receipts only"):
            pack_peer_message(self.wasm, EVENT_BYTES)
        message = pack_message(self.wasm, MESSAGE_SCHEMA, EVENT_BYTES, max_payload_bytes=MAX_REFERENCE_BYTES)
        with self.assertRaisesRegex(ValueError, "references and receipts only"):
            open_peer_message(self.wasm, message)


if __name__ == "__main__":
    unittest.main()
