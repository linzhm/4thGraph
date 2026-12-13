"""Check exact signed archive notice bytes and the pinned BTP handoff."""

from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fourthgraph" / "namespace"))

from bsv_archive_notice import (ArchiveNotice, BTP_PROFILE, MAX_CARRIER_BYTES, MAX_MESSAGE_BYTES,
                                MAX_NOTICE_BYTES, MESSAGE_SCHEMA, carrier_message, open_carrier_message)
from bsv_signed_zone_store import ArchiveRef, MAX_ARCHIVE_BYTES
from bsv_zone_io import json_bytes
from wasm_session import WasmSession


REFERENCE = ArchiveRef("11" * 32, "22" * 32, 114, 1, "33" * 32, "pay.mo", "44" * 32, 256)
NOTICE = ArchiveNotice(REFERENCE, "ab" * 32 + ":42")


class ArchiveNoticeTests(unittest.TestCase):
    def test_exact_wire_and_stable_digest_bind_reference_and_lease(self):
        wire = NOTICE.encode()
        self.assertEqual(ArchiveNotice.decode(wire), NOTICE)
        self.assertEqual(NOTICE.notice_id, sha256(wire).hexdigest())
        substitutions = [replace(NOTICE, lease_outpoint="ab" * 32 + ":43"),
                         replace(NOTICE, reference=replace(REFERENCE, object_digest="45" * 32)),
                         replace(NOTICE, reference=replace(REFERENCE, target="46" * 32))]
        self.assertTrue(all(other.notice_id != NOTICE.notice_id for other in substitutions))

    def test_rejects_ambiguous_or_invalid_notice_bytes(self):
        wire = NOTICE.encode()
        invalid = [b"", b" " * (MAX_NOTICE_BYTES + 1), bytearray(wire), wire + b"\n",
                   wire.replace(b"/1\"", b"/2\"", 1), wire.replace(b'"size":256', b'"size":true'),
                   wire.replace(b'"size":256', b'"size":256,"size":256'),
                   json_bytes({"lease_outpoint": NOTICE.lease_outpoint, **json.loads(wire)})]
        for candidate in invalid:
            with self.subTest(candidate=repr(candidate)[:72]), self.assertRaises(ValueError):
                ArchiveNotice.decode(candidate)

    def test_enforces_canonical_lease_outpoint(self):
        for outpoint in [None, "AB" * 32 + ":0", "ab" * 32 + ":00", "ab" * 32 + ":-1",
                         "ab" * 32 + ":4294967296", "ab" * 32 + ":0\n"]:
            with self.subTest(outpoint=outpoint), self.assertRaisesRegex(ValueError, "canonical Lease outpoint"):
                ArchiveNotice(REFERENCE, outpoint)


@unittest.skipUnless(os.environ.get("YNS_TEST_ARCHIVE_NOTICE_WASM") == "1", "enable the pinned BTP WASM test")
class ArchiveNoticeWasmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.wasm = cls.enterClassContext(WasmSession(os.environ["YNS_DIRECT_ZONE_MANIFEST"],
                                                    os.environ["YNS_DIRECT_ZONE_MANIFEST_SHA256"]))

    def test_round_trip_largest_archive_reference(self):
        maximal = replace(REFERENCE, domain=("a" * 63 + "." + "a" * 63), height=2**32 - 1,
                          sequence=2**53 - 1, size=MAX_ARCHIVE_BYTES)
        notice = ArchiveNotice(maximal, "ab" * 32 + ":4294967295")
        raw = carrier_message(self.wasm, notice)
        self.assertEqual(open_carrier_message(self.wasm, raw), notice)
        self.assertEqual(raw, carrier_message(self.wasm, notice))
        self.assertEqual(len(raw), 1612)

    def test_rejects_other_transaction_framing_and_message_encodings(self):
        raw = carrier_message(self.wasm, NOTICE)
        document = json.loads(raw)
        carrier = document["carrier"]
        other = "02000000" + carrier[8:]
        packet = json_bytes({"command": "unwrap_update_btp", "profile": BTP_PROFILE, "txfull": other})
        reply = json.loads(self.wasm.call("state", "unwrap_update_btp", packet))
        self.assertEqual(reply["status"], "ok")
        self.assertEqual(bytes.fromhex(reply["value"]["payload"]), NOTICE.encode())
        wrong_payload = carrier.replace(b"pay.mo".hex(), b"pay.MO".hex(), 1)
        self.assertNotEqual(wrong_payload, carrier)
        invalid = [raw + b"\n", b" " * (MAX_MESSAGE_BYTES + 1),
                   json_bytes({"schema": "yns.other/1", "carrier": carrier}),
                   *(json_bytes({"schema": MESSAGE_SCHEMA, "carrier": alternative}) for alternative in
                     (other, wrong_payload, carrier.upper(), " " + carrier, carrier[:-1],
                      "00" * (MAX_CARRIER_BYTES + 1)))]
        for candidate in invalid:
            with self.subTest(candidate=repr(candidate)[:72]), self.assertRaises(ValueError):
                open_carrier_message(self.wasm, candidate)


if __name__ == "__main__":
    unittest.main()
