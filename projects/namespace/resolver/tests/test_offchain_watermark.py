"""Exercise the signed Zone resolver's durable snapshot ordering boundary."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from yns_offchain_watermark import SnapshotWatermarks, Watermark, signed_cache_ttl


class SnapshotWatermarksTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "snapshots.sqlite"
        self.store = SnapshotWatermarks(self.path)
        self.scope = "11" * 32
        self.old = "22" * 32
        self.new = "33" * 32

    def test_restart_cannot_turn_an_older_snapshot_into_a_first_observation(self):
        self.assertIsNone(self.store.lookup(self.scope))
        self.assertEqual(self.store.observe(self.scope, 1, self.old), "accepted")
        self.assertEqual(self.store.observe(self.scope, 2, self.new), "accepted")
        restarted = SnapshotWatermarks(self.path)
        self.assertEqual(restarted.observe(self.scope, 1, self.old), "rollback")
        self.assertEqual(restarted.observe(self.scope, 2, self.new), "duplicate")
        self.assertEqual(restarted.lookup(self.scope), Watermark(2, self.new, False))

    def test_conflict_survives_restart_and_only_a_higher_sequence_clears_it(self):
        self.assertEqual(self.store.observe(self.scope, 10, self.old), "accepted")
        self.assertEqual(self.store.observe(self.scope, 10, self.new), "conflict")
        restarted = SnapshotWatermarks(self.path)
        self.assertEqual(restarted.lookup(self.scope), Watermark(10, self.old, True))
        self.assertEqual(restarted.observe(self.scope, 10, self.old), "conflict")
        self.assertEqual(restarted.observe(self.scope, 10, self.new), "conflict")
        self.assertEqual(restarted.observe(self.scope, 9, self.new), "rollback")
        self.assertEqual(restarted.observe(self.scope, 11, self.new), "accepted")
        self.assertEqual(self.store.lookup(self.scope), Watermark(11, self.new, False))

    def test_migration_scope_and_full_unsigned_sequence(self):
        highest = (1 << 64) - 1
        other_scope = "ab" * 32
        self.assertEqual(self.store.observe(self.scope, highest, self.old), "accepted")
        self.assertEqual(self.store.observe(self.scope, 1 << 63, self.new), "rollback")
        self.assertEqual(self.store.observe(other_scope, 0, self.new), "accepted")
        self.assertEqual(self.store.lookup(self.scope), Watermark(highest, self.old, False))
        self.assertEqual(self.store.lookup(other_scope), Watermark(0, self.new, False))
        for invalid in (True, -1, 1 << 64):
            with self.assertRaises(ValueError):
                self.store.observe(self.scope, invalid, self.new)
        self.assertEqual(self.store.lookup(self.scope), Watermark(highest, self.old, False))

    def test_concurrent_conflicting_publishers_cannot_both_be_accepted(self):
        barrier = Barrier(2, timeout=5)
        second = SnapshotWatermarks(self.path)

        def check(store, digest):
            barrier.wait()
            return store.observe(self.scope, 42, digest)

        with ThreadPoolExecutor(max_workers=2) as executor:
            left = executor.submit(check, self.store, self.old)
            right = executor.submit(check, second, self.new)
            self.assertCountEqual([left.result(), right.result()], ["accepted", "conflict"])
        self.assertTrue(self.store.lookup(self.scope).conflicted)


class SignedCacheTTLTests(unittest.TestCase):
    def test_ttl_uses_the_latest_plausible_utc_now_and_never_rounds_up(self):
        self.assertEqual(signed_cache_ttl(3, not_after=100, time_upper=90), 3)
        self.assertEqual(signed_cache_ttl(15, not_after=100, time_upper=90.1), 9)
        self.assertEqual(signed_cache_ttl(15, not_after=100, time_upper=99.1), 0)
        self.assertEqual(signed_cache_ttl(15, not_after=100, time_upper=100), 0)
        with self.assertRaises(ValueError):
            signed_cache_ttl(15, not_after=100, time_upper=float("nan"))


if __name__ == "__main__":
    unittest.main()
