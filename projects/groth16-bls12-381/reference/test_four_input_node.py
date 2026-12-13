"""Test the Node replay result gate with ordinary accepted, rejected and timed-out cases."""

import unittest

from replay_four_input_node import exit_code


class NodeReplayResultTests(unittest.TestCase):
    def test_matching_verdicts_pass(self):
        self.assertEqual(exit_code({
            "matching": {"expected": "accepted", "verdict": "accepted"},
            "crossed": {"expected": "rejected", "verdict": "rejected"},
        }), 0)

    def test_timeout_leaves_a_crossed_statement_undecided(self):
        self.assertEqual(exit_code({
            "matching": {"expected": "accepted", "verdict": "accepted"},
            "crossed": {"expected": "rejected", "verdict": "undecided"},
        }), 3)

    def test_timeout_does_not_mask_an_unexpected_acceptance(self):
        self.assertEqual(exit_code({
            "matching": {"expected": "accepted", "verdict": "undecided"},
            "crossed": {"expected": "rejected", "verdict": "accepted"},
        }), 1)
