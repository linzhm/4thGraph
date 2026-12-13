import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from yns_online_policy import OnlinePolicy, OnlinePolicyError, ViewBinding


ROOT = dict(network="01" * 32, root_txid="02" * 32, root_vout=1,
            rules="03" * 32, target="04" * 32, height=100)


class ControlledClock:
    def __init__(self):
        self.tick = 10.0
        self.low = 1000.0
        self.high = 1000.0

    def clock(self):
        return self.tick

    def utc(self):
        return self.low, self.high

    def advance(self, seconds):
        self.tick += seconds
        self.low += seconds
        self.high += seconds


class OnlinePolicyTests(unittest.TestCase):
    def setUp(self):
        self.time = ControlledClock()
        self.policy = OnlinePolicy(clock=self.time.clock, utc=self.time.utc,
                                   max_view_age=10, max_utc_width=2, clock_slack=1)
        self.binding = ViewBinding(**ROOT)

    def test_unapproved_and_expiry_boundary_fail_closed(self):
        with self.assertRaises(OnlinePolicyError):
            self.policy.begin(self.binding)
        self.policy.approve(self.binding)
        ticket, _ = self.policy.begin(self.binding)
        self.time.advance(9.9)
        self.policy.finish(ticket)
        self.time.advance(0.1)
        with self.assertRaises(OnlinePolicyError):
            self.policy.finish(ticket)
        with self.assertRaises(OnlinePolicyError):
            self.policy.begin(self.binding)

    def test_same_height_different_branch_or_trust_domain_never_matches(self):
        self.policy.approve(self.binding)
        for field, value in (("target", "05" * 32), ("network", "05" * 32),
                             ("root_txid", "05" * 32), ("root_vout", 2),
                             ("rules", "05" * 32), ("height", 101)):
            with self.subTest(field=field):
                with self.assertRaises(OnlinePolicyError):
                    self.policy.begin(ViewBinding(**(ROOT | {field: value})))

    def test_reorg_revokes_inflight_ticket_even_when_same_height(self):
        self.policy.approve(self.binding)
        old, _ = self.policy.begin(self.binding)
        branch = ViewBinding(**(ROOT | {"target": "05" * 32}))
        self.policy.approve(branch)
        with self.assertRaises(OnlinePolicyError):
            self.policy.finish(old)
        fresh, _ = self.policy.begin(branch)
        self.policy.finish(fresh)
        with self.assertRaises(OnlinePolicyError):
            self.policy.begin(self.binding)

    def test_same_view_reapproval_invalidates_old_ticket(self):
        self.policy.approve(self.binding)
        old, _ = self.policy.begin(self.binding)
        self.policy.approve(self.binding)
        with self.assertRaises(OnlinePolicyError):
            self.policy.finish(old)

    def test_revocation_and_new_process_require_approval(self):
        self.policy.approve(self.binding)
        old, _ = self.policy.begin(self.binding)
        self.policy.revoke()
        with self.assertRaises(OnlinePolicyError):
            self.policy.finish(old)
        restarted = OnlinePolicy(clock=self.time.clock, utc=self.time.utc, max_view_age=10,
                                 max_utc_width=2, clock_slack=1)
        with self.assertRaises(OnlinePolicyError):
            restarted.begin(self.binding)

    def test_ticket_cannot_cross_policy_instances_or_reestablishment(self):
        self.policy.approve(self.binding)
        old, _ = self.policy.begin(self.binding)
        replacement = OnlinePolicy(clock=self.time.clock, utc=self.time.utc, max_view_age=10,
                                   max_utc_width=2, clock_slack=1)
        replacement.approve(self.binding)
        with self.assertRaises(ValueError):
            replacement.finish(old)
        self.time.low -= 5
        self.time.high -= 5
        with self.assertRaises(OnlinePolicyError):
            self.policy.finish(old)
        self.time.low += 5
        self.time.high += 5
        reestablished = OnlinePolicy(clock=self.time.clock, utc=self.time.utc, max_view_age=10,
                                     max_utc_width=2, clock_slack=1)
        reestablished.approve(self.binding)
        with self.assertRaises(ValueError):
            reestablished.finish(old)

    def test_clock_callback_cannot_reenter_or_suppress_revocation_failure(self):
        self.policy.approve(self.binding)
        ticket, _ = self.policy.begin(self.binding)
        def malicious_clock():
            try:
                self.policy.revoke()
            except OnlinePolicyError:
                pass
            return self.time.utc()
        self.policy.utc = malicious_clock
        with self.assertRaises(OnlinePolicyError):
            self.policy.finish(ticket)
        self.policy.utc = self.time.utc
        with self.assertRaises(OnlinePolicyError):
            self.policy.begin(self.binding)

    def test_clock_callback_cannot_reenter_with_other_view(self):
        self.policy.approve(self.binding)
        other = ViewBinding(**(ROOT | {"target": "05" * 32}))
        def reenter():
            self.policy.approve(other)
            return self.time.utc()
        self.policy.utc = reenter
        with self.assertRaises(OnlinePolicyError):
            self.policy.begin(self.binding)

    def test_slow_clock_callback_cannot_bypass_view_expiry(self):
        self.policy.approve(self.binding)
        ticket, _ = self.policy.begin(self.binding)
        def slow():
            self.time.advance(10)
            return 1000.0, 1000.0
        self.policy.utc = slow
        with self.assertRaises(OnlinePolicyError):
            self.policy.finish(ticket)

    def test_slow_callback_expands_utc_uncertainty(self):
        self.policy.approve(self.binding)
        def slow():
            interval = self.time.utc()
            self.time.advance(1)
            return interval
        self.policy.utc = slow
        _, interval = self.policy.begin(self.binding)
        self.assertEqual(interval, (1000, 1001))

    def test_clock_rollback_latches_even_after_normal_reading(self):
        self.policy.approve(self.binding)
        ticket, _ = self.policy.begin(self.binding)
        self.time.advance(2)
        self.time.low -= 5
        self.time.high -= 5
        with self.assertRaises(OnlinePolicyError):
            self.policy.finish(ticket)
        self.time.low += 5
        self.time.high += 5
        with self.assertRaises(OnlinePolicyError):
            self.policy.approve(self.binding)

    def test_frozen_utc_and_monotonic_rollback_fail(self):
        self.policy.approve(self.binding)
        self.time.tick += 2
        with self.assertRaises(OnlinePolicyError):
            self.policy.begin(self.binding)
        other = OnlinePolicy(clock=self.time.clock, utc=self.time.utc, max_view_age=10,
                             max_utc_width=2, clock_slack=1)
        other.approve(self.binding)
        self.time.tick -= 1
        with self.assertRaises(OnlinePolicyError):
            other.begin(self.binding)

    def test_frequent_reads_cannot_hide_cumulative_clock_stall(self):
        self.policy.approve(self.binding)
        self.time.tick += 0.4
        self.policy.begin(self.binding)
        self.time.tick += 0.4
        self.policy.begin(self.binding)
        self.time.tick += 0.4
        with self.assertRaises(OnlinePolicyError):
            self.policy.begin(self.binding)

    def test_clock_cannot_backtrack_before_recovering_in_same_read(self):
        self.policy.approve(self.binding)
        values = iter((9, 10))
        self.policy.clock = lambda: next(values)
        with self.assertRaises(OnlinePolicyError):
            self.policy.begin(self.binding)
        self.policy.clock = self.time.clock
        with self.assertRaises(OnlinePolicyError):
            self.policy.begin(self.binding)

    def test_uncertain_clock_and_callback_failure_latch(self):
        self.policy.approve(self.binding)
        self.time.high += 3
        with self.assertRaises(OnlinePolicyError):
            self.policy.begin(self.binding)
        policy = OnlinePolicy(clock=self.time.clock, utc=lambda: 1 / 0,
                              max_view_age=10, max_utc_width=2, clock_slack=1)
        with self.assertRaises(OnlinePolicyError):
            policy.approve(self.binding)

    def test_invalid_values_rejected(self):
        for field, value in (("network", "bad"), ("height", True), ("root_vout", -1)):
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    ViewBinding(**(ROOT | {field: value}))
        for field, value in (("max_view_age", float("nan")), ("max_view_age", 10 ** 1000), ("max_utc_width", -1),
                             ("clock_slack", float("inf"))):
            params = dict(clock=self.time.clock, utc=self.time.utc, max_view_age=10,
                          max_utc_width=2, clock_slack=1) | {field: value}
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    OnlinePolicy(**params)


if __name__ == "__main__":
    unittest.main()
