"""Read the one pinned Charter transfer and project its permission-scoped activity."""

from pathlib import Path
import unittest

from charter_archive_activity import PAYMENT_TXID, _funding_scope, archived_transfer_activity


ARCHIVE = Path(__file__).resolve().parents[1] / "fixtures/two-slot-lifecycle-regtest"
ALICE = bytes.fromhex("02352bbf4a4cdd12564f93fa332ce333301d9ad40271f8107181340aef25be59d5")
BOB = bytes.fromhex("03421f5fc9a21065445c96fdb91c0c1e2f2431741c72713b4b99ddcb316f31e9fc")
PREVOUTS = frozenset((
    "ba7180f422885e00f6e3e962b30d6f09e75c87109c252a6d23daa1b8fe730070:0",
    "cdc9d608e80d9a54d96de8c04a9a4326217bfc7deee3511081e12d33354b21f2:0",
    "3a0bc89c359c6938096aac476398a0cbecb639c92ea0add9eb09e83899981fe8:1",
    "78b2f05551a61002860834ebe35c0dd015cff7d32d35a6f20fab41896061e625:1",
))


class ArchiveActivityTests(unittest.TestCase):
    def test_one_archived_transfer_has_exact_sender_and_recipient_views(self):
        sender = archived_transfer_activity(ARCHIVE, wallet_owners={ALICE}, visible_prevouts=PREVOUTS)
        recipient = archived_transfer_activity(ARCHIVE, wallet_owners={BOB}, visible_prevouts=PREVOUTS)
        self.assertEqual(sender["txid"], recipient["txid"])
        self.assertEqual(sender["txid"], PAYMENT_TXID)
        self.assertEqual(sender["outputs"][0]["outpoint"], f"{PAYMENT_TXID}:0")
        self.assertEqual(sender["outputs"][0]["output_sha256"],
                         "4f058d6ada463d5f56d2453b7bae28c9bb9e55610236715f3c6ef3d428606f9a")
        self.assertEqual([sender[k] for k in ("received_units", "sent_units", "change_units", "net_units")],
                         [0, 275, 225, -275])
        self.assertEqual([recipient[k] for k in ("received_units", "sent_units", "change_units", "net_units")],
                         [275, 0, 0, 275])
        self.assertEqual(sender["bsv_fee_satoshis"], 240_000)
        self.assertIsNone(recipient["semantics"])
        self.assertIsNone(recipient["inclusion"])

    def test_both_keys_under_one_wallet_show_internal_movement_and_no_gross_transfer(self):
        own = archived_transfer_activity(ARCHIVE, wallet_owners={ALICE, BOB}, visible_prevouts=PREVOUTS)
        self.assertEqual([own[k] for k in ("received_units", "sent_units", "change_units", "net_units")],
                         [0, 0, None, 0])

    def test_hidden_token_parent_and_mixed_ownership_remain_unknown(self):
        granted = set(PREVOUTS) - {"78b2f05551a61002860834ebe35c0dd015cff7d32d35a6f20fab41896061e625:1"}
        partial = archived_transfer_activity(ARCHIVE, wallet_owners={ALICE}, visible_prevouts=granted)
        self.assertEqual([partial[k] for k in ("received_units", "sent_units", "change_units", "net_units",
                                               "bsv_fee_satoshis")], [None] * 5)
        self.assertEqual(partial["outputs"][1]["owned_units"], 225)
        self.assertIsNone(_funding_scope([True, False]))


if __name__ == "__main__":
    unittest.main()
