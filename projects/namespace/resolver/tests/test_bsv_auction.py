"""Exercise public auction profile and replay entrypoints."""

import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from yns_bsv_auction import AuctionProfile, replay_announced_auction, replay_auction
from yns_gossip import ConfirmedEvents


CHECKOUT = os.environ.get("YNS_4THGRAPH_CHECKOUT")
KEY = "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"


@unittest.skipUnless(CHECKOUT, "set YNS_4THGRAPH_CHECKOUT to the pinned checkout")
class AuctionOperationsTests(unittest.TestCase):
    def test_profile_and_empty_replays_keep_their_public_interfaces(self):
        checkpoint = {"block_hash": "42" * 32, "height": 100}
        policy = {"chain": "00" * 32, "root": {"txid": "01" * 32, "vout": 0},
                  "root_owner": KEY, "recipient": KEY, "label": "mo", "generation": 1,
                  "min_price": 100, "lease_satoshis": 1000, "settle_fee": 100,
                  "response_blocks": 10, "term_blocks": 100}
        profile = AuctionProfile(policy, checkout=CHECKOUT)
        free = (bytes.fromhex("02" * 32), 0)
        bidder, zone = bytes.fromhex(KEY), bytes(32)
        self.assertEqual(len(profile.allocation_outputs()), 2)
        self.assertEqual(len(profile.opening_outputs(free, bidder, zone, 100)), 3)
        self.assertEqual(len(profile.bidding_outputs(free, bidder, zone, 110, bidder, 100)), 3)
        self.assertEqual(len(profile.settlement_outputs(free, bidder, 110)), 3)

        full = replay_auction(policy, [], checkout=CHECKOUT, checkpoint=checkpoint,
                              target=checkpoint["block_hash"], transaction_counts={})
        feed = ConfirmedEvents(checkpoint, checkout=CHECKOUT)
        observed = replay_announced_auction(policy, feed, checkout=CHECKOUT, target=checkpoint["block_hash"])
        self.assertEqual((full["status"], full["currentness"]), ("uninitialized", "complete_range"))
        self.assertEqual((observed["status"], observed["currentness"]), ("uninitialized", "observed_only"))


if __name__ == "__main__":
    unittest.main()
