"""Cache snapshots under concurrent replacement, spend and watermark writes."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'python'), str(ROOT / 'fourthgraph/namespace')]
from bsv_offchain_resolution import SignedAnswer, SignedLookupCache, query_id
from yns_cache import CachePolicy, View
from yns_offchain_watermark import SnapshotWatermarks


class GateWatermarks:
    """Pause a single real SQLite read before or after obtaining its mark."""
    def __init__(self, inner, *, after_read):
        self.inner = inner
        self.after_read = after_read
        self.ready, self.resume = Barrier(2, timeout=5), Barrier(2, timeout=5)
        self.first = True

    def lookup(self, scope):
        if not self.first:
            return self.inner.lookup(scope)
        self.first = False
        mark = self.inner.lookup(scope) if self.after_read else None
        self.ready.wait()
        self.resume.wait()
        return mark if self.after_read else self.inner.lookup(scope)


class SignedCacheConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name) / 'marks.sqlite'
        self.reader, self.writer = SnapshotWatermarks(path), SnapshotWatermarks(path)
        head = SimpleNamespace(domain='pay.mo', chain='a'*64,
            context={'namespace_root': {'txid': 'b'*64, 'vout': 0}}, rules='c'*64,
            target='d'*64, height=114, effective_expiry_height=200,
            parent_outpoint='parent:0', control_outpoint='lease:0')
        self.old = SignedAnswer('api.pay.mo', 'A', '192.0.2.1', head, 'e'*64, 'f'*64,
                                2, '1'*64, 100, 200, 1, 0)
        self.new = SignedAnswer('api.pay.mo', 'A', '192.0.2.2', head, 'd'*64, 'f'*64,
                                3, '2'*64, 100, 200, 60, 0)
        self.key = query_id(head, self.old.name, self.old.kind)
        self.view = View(head.target, head.height)
        self.assertEqual(self.writer.observe(self.old.scope, self.old.sequence, self.old.digest), 'accepted')

    def _cache(self, *, after_read):
        gate = GateWatermarks(self.reader, after_read=after_read)
        cache = SignedLookupCache(CachePolicy(60, 60, 60), gate, clock=lambda: 0)
        cache.store(self.old)
        return cache, gate

    def _lookup(self, cache):
        return cache.lookup(self.key, self.view, time_low=111, time_high=111, public_read=True)

    def test_replacement_during_watermark_read_never_combines_old_answer_and_new_ttl(self):
        cache, gate = self._cache(after_read=True)
        with ThreadPoolExecutor(max_workers=1) as pool:
            lookup = pool.submit(self._lookup, cache)
            gate.ready.wait()
            try:
                self.assertEqual(self.writer.observe(self.new.scope, self.new.sequence, self.new.digest), 'accepted')
                cache.store(self.new)
            finally:
                gate.resume.wait()
            self.assertIsNone(lookup.result(timeout=5))
        answer, ttl = self._lookup(cache)
        self.assertEqual((answer.value, ttl), (self.new.value, 60))

    def test_invalidate_and_reinsert_same_object_does_not_revive_inflight_read(self):
        cache, gate = self._cache(after_read=True)
        with ThreadPoolExecutor(max_workers=2) as pool:
            lookup = pool.submit(self._lookup, cache)
            gate.ready.wait()
            def invalidate_then_restore():
                cache.invalidate_outpoint(self.old.authority.control_outpoint)
                cache.store(self.old)
            change = pool.submit(invalidate_then_restore)
            try:
                # This completes before the watermark reader is released: no
                # cache lock may be held across the host's SQLite lookup.
                change.result(timeout=2)
            finally:
                gate.resume.wait()
            self.assertIsNone(lookup.result(timeout=5))
        self.assertEqual(self._lookup(cache), (self.old, 1))

    def test_conflict_recorded_before_watermark_read_makes_cache_miss(self):
        cache, gate = self._cache(after_read=False)
        with ThreadPoolExecutor(max_workers=1) as pool:
            lookup = pool.submit(self._lookup, cache)
            gate.ready.wait()
            try:
                self.assertEqual(self.writer.observe(self.old.scope, self.old.sequence, '3'*64), 'conflict')
            finally:
                gate.resume.wait()
            self.assertIsNone(lookup.result(timeout=5))
        self.assertIsNone(self._lookup(cache))

    def test_conflict_after_watermark_read_is_observed_on_next_lookup(self):
        cache, gate = self._cache(after_read=True)
        with ThreadPoolExecutor(max_workers=1) as pool:
            lookup = pool.submit(self._lookup, cache)
            gate.ready.wait()
            try:
                self.assertEqual(self.writer.observe(self.old.scope, self.old.sequence, '3'*64), 'conflict')
            finally:
                gate.resume.wait()
            self.assertEqual(lookup.result(timeout=5), (self.old, 1))
        self.assertIsNone(self._lookup(cache))

    def test_normal_ttl_is_fresh_before_deadline_and_misses_at_deadline(self):
        now = [0.0]
        cache = SignedLookupCache(CachePolicy(60, 60, 60), self.reader, clock=lambda: now[0])
        cache.store(self.old)
        self.assertEqual(self._lookup(cache), (self.old, 1))
        now[0] = 0.5
        self.assertEqual(self._lookup(cache), (self.old, 0))
        now[0] = 1.0
        self.assertIsNone(self._lookup(cache))

    def test_signed_utc_not_after_is_an_exclusive_boundary(self):
        cache = SignedLookupCache(CachePolicy(60, 60, 60), self.reader, clock=lambda: 0)
        cache.store(self.old)
        def at(high):
            return cache.lookup(self.key, self.view, time_low=199, time_high=high, public_read=True)
        self.assertEqual(at(199), (self.old, 1))
        # Fractional remaining seconds are rounded down for an advertised TTL.
        self.assertEqual(at(199.5), (self.old, 0))
        self.assertIsNone(at(200))

    def test_reentrant_clock_replacement_during_expired_lookup_fails_closed(self):
        state = {'replace': False, 'now': 0}
        def clock():
            if state['replace']:
                state['replace'] = False
                self.assertEqual(self.writer.observe(self.new.scope, self.new.sequence, self.new.digest), 'accepted')
                with self.assertRaisesRegex(RuntimeError, 're-enter'):
                    cache.store(self.new)
            return state['now']
        cache = SignedLookupCache(CachePolicy(60, 60, 60), self.reader, clock=clock)
        cache.store(self.old)
        state['replace'] = True
        state['now'] = 2  # The old timer has already expired.
        with self.assertRaisesRegex(RuntimeError, 're-enter'):
            self._lookup(cache)
        cache.store(self.new)
        self.assertEqual(self._lookup(cache), (self.new, 58))

    def test_reentrant_clock_store_during_store_cannot_create_mismatched_ttl(self):
        state = {'replace': True}
        # Same answer value and different TTL exercises LookupCache's own
        # duplicate optimization and the split signed-answer/timer state.
        replacement = SignedAnswer(self.new.name, self.new.kind, self.old.value, self.new.authority,
                                   self.new.root, self.new.scope, self.new.sequence, self.new.digest,
                                   self.new.not_before, self.new.not_after, self.new.ttl, self.new.verified_at)
        def clock():
            if state['replace']:
                state['replace'] = False
                with self.assertRaisesRegex(RuntimeError, 're-enter'):
                    cache.store(replacement)
            return 0
        cache = SignedLookupCache(CachePolicy(60, 60, 60), self.reader, clock=clock)
        with self.assertRaisesRegex(RuntimeError, 're-enter'):
            cache.store(self.old)
        self.assertIsNone(self._lookup(cache))
        cache.store(self.old)
        self.assertEqual(self._lookup(cache), (self.old, 1))

    def test_reentrant_clock_invalidation_during_store_fails_without_inserting(self):
        state = {'invalidate': True}
        def clock():
            if state['invalidate']:
                state['invalidate'] = False
                with self.assertRaisesRegex(RuntimeError, 're-enter'):
                    cache.invalidate_outpoint(self.old.authority.control_outpoint)
            return 0
        cache = SignedLookupCache(CachePolicy(60, 60, 60), self.reader, clock=clock)
        with self.assertRaisesRegex(RuntimeError, 're-enter'):
            cache.store(self.old)
        self.assertIsNone(self._lookup(cache))


if __name__ == '__main__':
    unittest.main()
