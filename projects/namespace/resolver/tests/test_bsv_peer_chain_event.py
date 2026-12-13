"""Replay confirmed Lease updates using a pinned 4thGraph parser and approved views."""

from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "fourthgraph" / "namespace"))

from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES
from bsv_peer_chain_event import DirectChainEventVerifier
from bsv_zone_io import decode, read_bounded
from test_bsv_direct_online_regtest import _view_prefix


ENV = ("YNS_DIRECT_SIGNED_DELEGATION_DIR", "YNS_DIRECT_SIGNED_DELEGATION_VIEW_SHA256", "YNS_DIRECT_FOURTHGRAPH")
ALTERNATE = ("YNS_DIRECT_CHAIN_EVENT_ALTERNATE_DIR", "YNS_DIRECT_CHAIN_EVENT_ALTERNATE_VIEW_SHA256")


def _read_fixture(directory, expected_digest):
    folder = Path(directory)
    raw = read_bounded(folder / "view.json", 1024 * 1024)
    if sha256(raw).hexdigest() != expected_digest:
        raise ValueError("fixture view does not match the locally approved digest")
    return decode(raw), decode(read_bounded(folder / "evidence.json", 4 * 1024 * 1024))["events"]


def _txid(event):
    return sha256(sha256(bytes.fromhex(event["transaction_hex"])).digest()).digest()[::-1].hex()


def _reference(event):
    return {"txid": _txid(event), "block_hash": event["block_hash"]}


@unittest.skipUnless(all(os.getenv(name) for name in ENV), "requires approved direct delegation node export")
class PeerChainEventTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.view, cls.events = _read_fixture(os.environ[ENV[0]], os.environ[ENV[1]])

    def chain_config(self, phase, view=None):
        view = self.view if view is None else view
        return {"profile": DIRECT_PROFILE, "rules": DIRECT_RULES, "chain": view["genesis"],
                "root_outpoint": view["root_outpoint"], "view": _view_prefix(view, phase),
                "fourthgraph": os.environ[ENV[2]]}

    def test_verifies_renewal_and_transfer_of_the_actual_child_lease(self):
        verifier = DirectChainEventVerifier(self.chain_config("child_transfer"))
        for change, previous, phase in (("child_renew", "child_settle", "renewed"),
                                        ("child_transfer", "child_renew", "child_transfer")):
            event = self.events[change]
            reference = _reference(event)
            spent = {"txid": _txid(self.events[previous]), "vout": 0}
            with self.subTest(change=change):
                result = verifier.verify(event, reference, spent_outpoint=spent)
                self.assertEqual(result, {**reference, "position": event["position"],
                                          "height": self.view["views"][phase]["height"], "input_index": 0,
                                          "target": verifier.target, "target_height": verifier.height})

    def test_rejects_wrong_input_id_block_position_and_tree_shape(self):
        config = self.chain_config("child_transfer")
        verifier = DirectChainEventVerifier(config)
        event = self.events["child_transfer"]
        reference = _reference(event)
        tracked = {"txid": _txid(self.events["child_renew"]), "vout": 0}
        block = self.events["parent_post_update"]["block_hash"]
        substituted_block = {**event, "block_hash": block}
        for candidate, claimed, spent in ((event, reference, {**tracked, "vout": 1}),
                                          (event, {**reference, "txid": "ee" * 32}, tracked),
                                          (event, {**reference, "block_hash": block}, tracked),
                                          (substituted_block, _reference(substituted_block), tracked),
                                          ({**event, "position": 0}, reference, tracked),
                                          ({**event, "siblings": ["aa" * 32]}, reference, tracked)):
            with self.subTest(claimed=claimed, spent=spent, position=candidate["position"],
                              siblings=candidate["siblings"]), self.assertRaises(ValueError):
                verifier.verify(candidate, claimed, spent_outpoint=spent)

        wrong_shape = deepcopy(config)
        wrong_shape["view"]["transaction_counts"][reference["block_hash"]] += 1
        with self.assertRaises(ValueError):
            DirectChainEventVerifier(wrong_shape).verify(event, reference, spent_outpoint=tracked)

        before_transfer = DirectChainEventVerifier(self.chain_config("current"))
        with self.assertRaises(ValueError):
            before_transfer.verify(event, reference, spent_outpoint=tracked)
        self.assertIsNone(verifier.verify(event, reference)["input_index"])

    @unittest.skipUnless(all(os.getenv(name) for name in ALTERNATE), "requires a second approved direct branch")
    def test_same_txid_in_another_block_requires_its_own_approved_view(self):
        view, events = _read_fixture(os.environ[ALTERNATE[0]], os.environ[ALTERNATE[1]])
        first = self.events["child_transfer"]
        other = events["child_transfer"]
        self.assertEqual(_txid(first), _txid(other))
        self.assertNotEqual(first["block_hash"], other["block_hash"])
        verifier = DirectChainEventVerifier(self.chain_config("child_transfer", view))
        with self.assertRaises(ValueError):
            verifier.verify(first, _reference(first))
        self.assertEqual(verifier.verify(other, _reference(other))["block_hash"], other["block_hash"])


if __name__ == "__main__":
    unittest.main()
