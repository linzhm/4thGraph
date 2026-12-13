"""Exercise a gossip receiver with only headers, raw events and inclusion paths."""

from hashlib import sha256
from contextlib import contextmanager
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from test_bsv_coverage import block, hash256, tx
from test_bsv_transfer import CHECKOUT, HAS_CRYPTOGRAPHY, _keys, _signed_unlock


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from yns_bsv_transfer import build_transfer
from yns_fourthgraph import _backend, assemble, build
from yns_gossip import ConfirmedEvents, GossipIndex


def _event(selected, position):
    """Generate the message shown to the receiver, deriving a path only on the sender."""
    transaction_hex = selected["transactions"][position]
    nodes = [hash256(bytes.fromhex(raw)) for raw in selected["transactions"]]
    index = position
    siblings = []
    while len(nodes) > 1:
        sibling = index ^ 1
        if sibling < len(nodes):
            siblings.append(nodes[sibling][::-1].hex())
        if len(nodes) % 2:
            nodes.append(nodes[-1])
        nodes = [hash256(left + right) for left, right in zip(nodes[::2], nodes[1::2], strict=True)]
        index //= 2
    return {
        "transaction_hex": transaction_hex,
        "block_hash": hash256(bytes.fromhex(selected["header_hex"]))[::-1].hex(),
        "position": position,
        "siblings": siblings,
    }


@unittest.skipUnless(CHECKOUT and HAS_CRYPTOGRAPHY, "set YNS_4THGRAPH_CHECKOUT and install cryptography")
class GossipTests(unittest.TestCase):
    def setUp(self):
        (payments,) = _backend(CHECKOUT, ("native_payments",))
        self.owner, owner_pub = _keys(1)
        self.next_owner, self.next_pub = _keys(2)
        _, self.latest_pub = _keys(3)
        self.funder, funder_pub = _keys(4)
        self.funding_lock = payments.p2pk_lock(funder_pub).hex()
        self.parent = tx(bytes([1]) * 32, 1, value=1_000, lock=payments.p2pk_lock(owner_pub)).hex()
        self.funding_one = tx(bytes([2]) * 32, 2, value=2_000, lock=bytes.fromhex(self.funding_lock)).hex()
        self.funding_two = tx(bytes([3]) * 32, 3, value=2_000, lock=bytes.fromhex(self.funding_lock)).hex()
        self.anchor = bytes([42]) * 32
        self.checkpoint = {"block_hash": self.anchor[::-1].hex(), "height": 1000}
        self.lease = {
            "namespace": sha256(b"gossip namespace").hexdigest(),
            "name": "pay.mo",
            "generation": 1,
            "expiry_height": 1020,
            "zone_root": sha256(b"gossip zone").hexdigest(),
            "owner": owner_pub.hex(),
            "outpoint": {"txid": hash256(bytes.fromhex(self.parent))[::-1].hex(), "vout": 0},
            "satoshis": 1_000,
        }

        self.transfer_one = self._transfer(self.lease, self.parent, self.owner, self.next_pub, self.funding_one)
        next_lease = self.lease | {
            "owner": self.next_pub.hex(), "outpoint": {"txid": self.transfer_one["txid"], "vout": 0},
        }
        self.transfer_two = self._transfer(
            next_lease, self.transfer_one["transaction_hex"], self.next_owner, self.latest_pub, self.funding_two,
        )
        first_raw = bytes.fromhex(self.transfer_one["transaction_hex"])
        second_raw = bytes.fromhex(self.transfer_two["transaction_hex"])
        self.first, first_hash = block(self.anchor, [tx(), tx(bytes([5]) * 32, 1), first_raw], 1)
        self.second, second_hash = block(first_hash, [tx(), second_raw], 2)
        self.first_event = _event(self.first, 2)
        self.second_event = _event(self.second, 1)
        self.counts = {first_hash[::-1].hex(): 3, second_hash[::-1].hex(): 2}
        self.target = second_hash[::-1].hex()

    def _transfer(self, lease, previous, key, next_pub, funding):
        plan = build_transfer(
            lease, previous, next_pub.hex(), CHECKOUT,
            funding=[{"previous_transaction_hex": funding, "vout": 0}],
            fee_satoshis=100, change_script_hex=self.funding_lock,
        )
        unlocks = [
            _signed_unlock(signer, request)
            for signer, request in zip((key, self.funder), plan["candidate"]["signing_requests"], strict=True)
        ]
        return assemble(plan["intent"], unlocks, CHECKOUT)

    def _index(self, *, max_events=256):
        index = GossipIndex(self.lease, self.checkpoint, CHECKOUT, max_events=max_events)
        index.register_branch(
            [self.first["header_hex"], self.second["header_hex"]], self.counts, target=self.target,
        )
        return index

    def test_copied_index_uses_its_checkout_for_backend_operations(self):
        from yns_namespace import _ACTIVE

        index = ConfirmedEvents(self.checkpoint, CHECKOUT).at_checkpoint(self.checkpoint)
        original = index.tx.hash256
        checked = []

        def hash_in_session(data):
            state = _ACTIVE.get()
            self.assertTrue(state is not None and state["active"])
            checked.append(True)
            return original(data)

        with patch.object(index.tx, "hash256", side_effect=hash_in_session):
            index.register_branch([self.first["header_hex"]], self.counts,
                                  target=self.first_event["block_hash"])
            index.validate_event(self.first_event)
            index.ingest(self.first_event)
            index.confirmed_events(self.first_event["block_hash"])
        self.assertTrue(checked)

    def test_session_failure_does_not_commit_and_fork_is_independent(self):
        from yns_namespace import approved_session

        @contextmanager
        def fail_on_exit(checkout):
            with approved_session(checkout):
                yield
            raise ValueError("source recheck failed")

        index = ConfirmedEvents(self.checkpoint, CHECKOUT)
        with patch("yns_gossip.approved_session", fail_on_exit):
            with self.assertRaisesRegex(ValueError, "source recheck failed"):
                index.register_branch([self.first["header_hex"]], self.counts,
                                      target=self.first_event["block_hash"])
        self.assertFalse(index.has_confirmation_block(self.first_event["block_hash"]))
        index.register_branch([self.first["header_hex"]], self.counts, target=self.first_event["block_hash"])
        with patch("yns_gossip.approved_session", fail_on_exit):
            with self.assertRaisesRegex(ValueError, "source recheck failed"):
                index.ingest(self.first_event)
        self.assertEqual(index.inventory(), [])
        for disk in (False, True):
            with self.subTest(disk=disk):
                if disk:
                    index.use_disk_storage()
                fork = index.fork()
                fork.ingest(self.first_event)
                self.assertEqual(index.inventory(), [])
                self.assertEqual(len(fork.inventory()), 1)

    def test_missing_event_recovered_by_inventory_exchange_and_pull(self):
        sender, receiver = self._index(), self._index()
        sender.ingest(self.first_event)
        sender.ingest(self.second_event)
        receiver.ingest(self.first_event)
        before = receiver.view(self.target)
        self.assertEqual(before["lease"]["owner"], self.next_pub.hex())
        self.assertFalse(before["latest_proven"])

        missing = sender.delta(receiver.inventory())
        self.assertEqual(missing, [self.second_event])
        receiver.ingest(missing[0])
        after = receiver.view(self.target)
        self.assertEqual(after, sender.view(self.target))
        self.assertEqual(after["lease"]["owner"], self.latest_pub.hex())
        self.assertFalse(after["latest_proven"])
        self.assertEqual(sender.delta(receiver.inventory()), [])
        self.assertEqual(len(receiver.inventory()), 2)
        receiver.ingest(self.second_event)
        self.assertEqual(len(receiver.inventory()), 2)

    def test_reversed_same_block_events_wait_for_their_predecessor(self):
        selected, digest = block(self.anchor, [
            tx(), bytes.fromhex(self.transfer_one["transaction_hex"]), bytes.fromhex(self.transfer_two["transaction_hex"]),
        ], 3)
        target = digest[::-1].hex()
        index = self._index()
        index.register_branch([selected["header_hex"]], {target: 3}, target=target)
        index.ingest(_event(selected, 2))
        pending = index.view(target)
        self.assertEqual(pending["unlinked"][0]["txid"], self.transfer_two["txid"])
        self.assertEqual(pending["lease"], self.lease)
        self.assertFalse(pending["latest_proven"])
        index.ingest(_event(selected, 1))
        recovered = index.view(target)
        self.assertEqual(recovered["unlinked"], [])
        self.assertEqual(recovered["lease"]["owner"], self.latest_pub.hex())
        self.assertEqual([event["position"] for event in recovered["applied"]], [1, 2])

    def test_raw_transaction_padding_path_and_position_must_match(self):
        index = self._index()
        self.assertEqual(len(self.first_event["siblings"]), 1)  # Last leaf of an odd-sized block.
        for event, problem in (
            (self.first_event | {"transaction_hex": self.transfer_two["transaction_hex"]}, "match the accepted header"),
            (self.first_event | {"siblings": ["15" * 32]}, "match the accepted header"),
            (self.first_event | {"siblings": []}, "incomplete"),
            (self.first_event | {"siblings": self.first_event["siblings"] + ["00" * 32]}, "extra"),
            (self.first_event | {"siblings": self.first_event["siblings"] + [None]}, "hexadecimal"),
            (self.first_event | {"position": 3}, "transaction position"),
            (self.first_event | {"position": True}, "transaction position"),
            (self.first_event | {"block_hash": self.target}, "transaction position"),
            (self.first_event | {"transaction_count": 3}, "unknown fields"),
        ):
            with self.subTest(problem=problem), self.assertRaisesRegex(ValueError, problem):
                index.ingest(event)
        self.assertEqual(index.inventory(), [])

    def test_same_transaction_on_same_height_branches_is_stored_twice(self):
        alternate, digest = block(self.anchor, [tx(), bytes.fromhex(self.transfer_one["transaction_hex"])], 4)
        target = digest[::-1].hex()
        index = self._index()
        index.register_branch([alternate["header_hex"]], {target: 2}, target=target)
        index.ingest(self.first_event)
        index.ingest(_event(alternate, 1))
        self.assertEqual(len(index.inventory()), 2)
        self.assertEqual({event["txid"] for event in index.inventory()}, {self.transfer_one["txid"]})
        self.assertEqual(index.view(self.first_event["block_hash"])["applied"][0]["position"], 2)
        self.assertEqual(index.view(target)["applied"][0]["position"], 1)
        self.assertEqual(index.confirmed_events(target)[0][:3], (target, 1001, 1))

    def test_confirmed_markerless_spend_tombstones_the_selected_branch(self):
        burn_intent = {
            "inputs": [{"previous_transaction_hex": self.parent, "vout": 0}],
            "outputs": [{"satoshis": 900, "script_hex": self.funding_lock}],
        }
        request = build(burn_intent, CHECKOUT)["signing_requests"][0]
        signed = assemble(burn_intent, [_signed_unlock(self.owner, request)], CHECKOUT)
        alternate, digest = block(self.anchor, [tx(), bytes.fromhex(signed["transaction_hex"])], 5)
        target = digest[::-1].hex()
        index = self._index()
        index.register_branch([alternate["header_hex"]], {target: 2}, target=target)
        index.ingest(self.first_event)
        index.ingest(_event(alternate, 1))
        self.assertEqual(index.view(self.first_event["block_hash"])["lease"]["owner"], self.next_pub.hex())
        end = index.view(target)
        self.assertEqual(end["status"], "spent_without_successor")
        self.assertIsNone(end["lease"])
        self.assertEqual(end["applied"][0]["reason"], "missing_transfer_outputs")
        self.assertFalse(end["latest_proven"])

    def test_peers_can_agree_while_both_omitting_a_confirmed_spend(self):
        first, second = self._index(), self._index()
        self.assertEqual(first.inventory(), second.inventory())
        self.assertEqual(first.delta(second.inventory()), [])
        for peer in (first, second):
            result = peer.view(self.target)
            self.assertEqual(result["status"], "historical")
            self.assertEqual(result["lease"], self.lease)
            self.assertFalse(result["latest_proven"])

    def test_base_index_checks_headers_and_independent_counts_and_limits_storage(self):
        index = ConfirmedEvents(self.checkpoint, CHECKOUT, max_events=1)
        with self.assertRaisesRegex(ValueError, "outside the caller-selected"):
            index.register_branch([self.second["header_hex"]], self.counts, target=self.target)
        with self.assertRaisesRegex(ValueError, "authenticated transaction count"):
            index.register_branch([self.first["header_hex"]], {}, target=self.first_event["block_hash"])
        with self.assertRaisesRegex(ValueError, "registered post-checkpoint"):
            index.ingest(self.first_event)
        index.register_branch([self.first["header_hex"]], self.counts, target=self.first_event["block_hash"])
        index.register_branch([self.second["header_hex"]], self.counts, target=self.target)
        self.assertEqual(index.target_height(self.target), 1002)
        index.ingest(self.first_event)
        index.ingest(self.first_event)
        with self.assertRaisesRegex(ValueError, "inventory limit"):
            index.ingest(self.second_event)
        self.assertEqual(index.confirmed_events(self.target)[0][3].txid(), self.transfer_one["txid"])


if __name__ == "__main__":
    unittest.main()
