"""Check the fail-closed boundary between node polling and Overlay approval."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_bsv_node_view import Node
from bsv_node_view import LocalNodeView
from bsv_overlay_node_approval import NodeApprovalPublisher, read_overlay_approval
from bsv_zone_io import save_atomic
from yns_online_policy import OnlinePolicy, OnlinePolicyError, ViewBinding


class OverlayNodeApprovalTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "approval.json"
        self.node = Node()
        self.policy = OnlinePolicy(clock=lambda: 0, utc=lambda: (1000, 1000),
                                   max_view_age=30, max_utc_width=1, clock_slack=1)
        self.adapter = LocalNodeView(
            policy=self.policy, rpc=self.node.rpc,
            chain_config={"chain": self.node.genesis, "rules": "22" * 32,
                          "root_outpoint": {"txid": "33" * 32, "vout": 0}},
            checkpoint={"block_hash": self.node.one, "height": 1},
        )
        self.publisher = NodeApprovalPublisher(self.adapter, self.path, lease_ms=5000)

    def test_revokes_before_fetching_new_headers_and_rotates_generation_on_return(self):
        self.assertEqual(self.publisher.poll()["status"], "approved")
        view, first = read_overlay_approval(self.path)
        self.assertEqual(view["target"], self.node.two)
        self.assertEqual(self.publisher.poll()["status"], "approved")
        self.assertEqual(read_overlay_approval(self.path)[1], first)

        invalidated_during_fetch = []

        def inspect(method, args):
            if method == "getblockheader":
                with self.assertRaises((OSError, ValueError)):
                    read_overlay_approval(self.path)
                invalidated_during_fetch.append(args)

        self.node.branch[-1] = self.node.other
        self.node.hook = inspect
        self.assertEqual(self.publisher.poll()["status"], "approved")
        self.assertTrue(invalidated_during_fetch)
        view, second = read_overlay_approval(self.path)
        self.assertEqual(view["target"], self.node.other)
        self.assertNotEqual(second, first)

        self.node.branch[-1] = self.node.two
        self.assertEqual(self.publisher.poll()["status"], "approved")
        view, returned = read_overlay_approval(self.path)
        self.assertEqual(view["target"], self.node.two)
        self.assertNotIn(returned, (first, second))

    def test_rpc_failure_and_expiration_are_unavailable(self):
        self.assertEqual(self.publisher.poll()["status"], "approved")
        envelope = json.loads(self.path.read_bytes())
        envelope["not_after_ms"] = 0
        self.path.write_text(json.dumps(envelope), encoding="utf-8")
        with self.assertRaises(ValueError):
            read_overlay_approval(self.path)

        def disconnected(*_):
            raise ConnectionError("node disconnected")

        self.node.hook = disconnected
        self.assertEqual(self.publisher.poll()["status"], "unavailable")
        with self.assertRaises((OSError, ValueError)):
            read_overlay_approval(self.path)

    def test_gap_rotates_generation_without_restarting_same_tip_age(self):
        tick = 0
        self.policy.clock = lambda: tick
        self.policy.utc = lambda: (1000 + tick, 1000 + tick)
        self.policy.max_view_age = 5
        self.publisher = NodeApprovalPublisher(self.adapter, self.path, lease_ms=500)
        with patch('bsv_overlay_node_approval._now_ms', lambda: 1_000_000 + int(tick * 1000)):
            self.assertEqual(self.publisher.poll()['status'], 'approved')
            first_view, first_generation = read_overlay_approval(self.path)
            first_ticket, _ = self.policy.begin(ViewBinding(self.node.genesis, '33' * 32, 0, '22' * 32,
                                                            first_view['target'], first_view['height']))
            tick = 1
            self.assertEqual(self.publisher.poll()['status'], 'approved')
            _, resumed_generation = read_overlay_approval(self.path)
            self.assertNotEqual(resumed_generation, first_generation)
            with self.assertRaises(OnlinePolicyError):
                self.policy.finish(first_ticket)

            tick = 4.75
            self.assertEqual(self.publisher.poll()['status'], 'approved')
            self.assertEqual(json.loads(self.path.read_bytes())['not_after_ms'], 1_005_000)
            tick = 5
            self.assertEqual(self.publisher.poll()['status'], 'unavailable')
            self.assertEqual(self.publisher.poll()['status'], 'unavailable')
            with self.assertRaises(ValueError):
                read_overlay_approval(self.path)

            self.node.branch[-1] = self.node.other
            self.assertEqual(self.publisher.poll()['status'], 'approved')
            self.assertEqual(read_overlay_approval(self.path)[0]['target'], self.node.other)

    def test_write_crossing_prior_expiry_reissues_generation_without_extending_deadline(self):
        wall = 1_000_000
        self.publisher = NodeApprovalPublisher(self.adapter, self.path, lease_ms=500)
        with patch('bsv_overlay_node_approval._now_ms', lambda: wall):
            self.assertEqual(self.publisher.poll()['status'], 'approved')
            _, previous = read_overlay_approval(self.path)
            wall += 400
            writes = []

            def delayed_write(path, data):
                nonlocal wall
                if not writes:
                    wall += 150
                save_atomic(path, data)
                writes.append(json.loads(data))

            with patch('bsv_overlay_node_approval.save_atomic', delayed_write):
                self.assertEqual(self.publisher.poll()['status'], 'approved')
            self.assertEqual(len(writes), 2)
            self.assertEqual(writes[0]['generation'], previous)
            self.assertNotEqual(writes[1]['generation'], previous)
            self.assertEqual(writes[0]['not_after_ms'], writes[1]['not_after_ms'])
            self.assertEqual(read_overlay_approval(self.path)[1], writes[1]['generation'])
