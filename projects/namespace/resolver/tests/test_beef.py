"""Exercise BEEF transport and independent point-proof verification."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from test_bsv_coverage import block, hash256, tx
from test_gossip import _event


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from yns_beef import BEEF_V1, export_beef_v1, verify_beef_v1
from yns_gossip import ConfirmedEvents
from yns_spend_checkpoint import prepare_spend_checkpoint
from test_bsv_coverage import CHECKOUT


@unittest.skipUnless(CHECKOUT, "set YNS_4THGRAPH_CHECKOUT to the pinned checkout")
class BeefTests(unittest.TestCase):
    def setUp(self):
        self.anchor = bytes([42]) * 32
        self.checkpoint = {"block_hash": self.anchor[::-1].hex(), "height": 1000}
        self.opening = tx(bytes([7]) * 32, 3, value=120)
        self.first_bid = tx(hash256(self.opening), 0, value=100)
        self.settlement = tx(hash256(self.first_bid), 0, value=90)
        self.first, first_hash = block(self.anchor, [tx(), tx(bytes([8]) * 32), self.opening], 1)
        self.second, second_hash = block(first_hash, [tx(), self.first_bid, self.settlement], 2)
        self.target = second_hash[::-1].hex()
        self.events = [_event(self.first, 2), _event(self.second, 1), _event(self.second, 2)]
        self.txids = [hash256(raw)[::-1].hex() for raw in (self.opening, self.first_bid, self.settlement)]
        self.counts = {first_hash[::-1].hex(): 3, self.target: 3}

    def _feed(self):
        feed = ConfirmedEvents(self.checkpoint, CHECKOUT)
        feed.register_branch([self.first["header_hex"], self.second["header_hex"]], self.counts, target=self.target)
        return feed

    def _export(self, txids=None):
        feed = self._feed()
        for event in reversed(self.events):
            feed.ingest(event)
        return export_beef_v1(feed, target=self.target, txids=txids)

    def test_roundtrip_multiple_blocks_and_multiple_confirmed_transactions_in_one_block(self):
        payload = self._export()
        self.assertEqual(payload[:5], BEEF_V1 + b"\x03")
        receiver = self._feed()
        verified = verify_beef_v1(payload, receiver, target=self.target, expected_txids=self.txids)
        self.assertEqual(verified, self.events)
        self.assertEqual(receiver.inventory(), [])
        for event in verified:
            receiver.ingest(event)
        self.assertEqual(export_beef_v1(receiver, target=self.target), payload)

    def test_beef_and_spend_checkpoint_use_the_feed_session(self):
        from yns_namespace import _ACTIVE

        feed = self._feed()
        feed.ingest(self.events[0])
        original, checked = feed.tx.hash256, []

        def hash_in_session(data):
            state = _ACTIVE.get()
            self.assertTrue(state is not None and state["active"])
            checked.append(True)
            return original(data)

        with patch.object(feed.tx, "hash256", side_effect=hash_in_session):
            payload = export_beef_v1(feed, target=self.target)
            self.assertEqual(verify_beef_v1(payload, feed, target=self.target), self.events[:1])
            result = prepare_spend_checkpoint(feed, chain="00" * 32, anchor=self.checkpoint["block_hash"],
                                              target=self.target, blocks=[self.first, self.second], outpoints=[])
        self.assertEqual(result["coverage"]["target"], self.target)
        self.assertTrue(checked)

    def test_v1_wire_fields_and_byte_order_match_an_independent_construction(self):
        coinbase = tx()
        selected, end = block(self.anchor, [coinbase, self.opening], 3)
        target = end[::-1].hex()
        feed = self._feed()
        feed.register_branch([selected["header_hex"]], {target: 2}, target=target)
        feed.ingest(_event(selected, 1))
        known = (bytes.fromhex("0100beef01fde90301020000") + hash256(coinbase)
                 + b"\x01\x02" + hash256(self.opening) + b"\x01" + self.opening + b"\x01\x00")
        self.assertEqual(export_beef_v1(feed, target=target), known)
        self.assertEqual(verify_beef_v1(known, feed, target=target), [_event(selected, 1)])

    def test_valid_settlement_only_inclusion_is_not_a_complete_source_history(self):
        payload = self._export([self.txids[-1]])
        feed = self._feed()
        self.assertEqual(verify_beef_v1(payload, feed, target=self.target), self.events[-1:])
        with self.assertRaisesRegex(ValueError, "independently expected set"):
            verify_beef_v1(payload, feed, target=self.target, expected_txids=self.txids)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self._export(self.txids + ["11" * 32])

    def test_wrong_same_height_branch_and_forged_raw_transaction_are_rejected(self):
        source = self._export()
        receiver = self._feed()
        alternative, end = block(bytes.fromhex(self.events[0]["block_hash"])[::-1], [tx(), self.first_bid, self.opening], 7)
        target = end[::-1].hex()
        receiver.register_branch([alternative["header_hex"]], {target: 3}, target=target)
        with self.assertRaisesRegex(ValueError, "does not match the accepted header"):
            verify_beef_v1(source, receiver, target=target)
        altered_raw = tx(hash256(self.first_bid), 0, value=89)
        self.assertEqual(len(altered_raw), len(self.settlement))
        with self.assertRaisesRegex(ValueError, "does not match the actual raw transaction"):
            verify_beef_v1(source.replace(self.settlement, altered_raw), receiver, target=self.target)

    def test_rejects_noncanonical_counts_flags_references_and_trailing_data(self):
        base = self._export()
        receiver = self._feed()
        for data, reason in (
            (base[:4] + b"\xfd\x03\x00" + base[5:], "CompactSize"),
            (b"\x02" + base[1:], "V1 marker"),
            (base[:11] + b"\x03" + base[12:], "BUMP flags"),
            (base[:-1] + b"\x01", "canonical BUMP reference"),
            (base + b"\x00", "trailing bytes"),
            (base[:-1], "truncated BEEF"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                verify_beef_v1(data, receiver, target=self.target)


if __name__ == "__main__":
    unittest.main()
