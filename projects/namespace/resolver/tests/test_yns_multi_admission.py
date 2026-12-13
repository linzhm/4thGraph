"""Multiple actual signed snapshots with real SQLite and synthetic record proofs."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
import unittest

import test_yns_online_admission as fixture
from bsv_online_admission import admit_candidates
from yns_offchain_watermark import Watermark
from yns_online_policy import OnlinePolicyError, ViewBinding


class MultiAdmissionTests(fixture.AdmissionTests):
    def test_highest_and_same_sequence_conflict(self):
        one, two = self.candidate(1), self.candidate(2, root='dd'*32)
        ticket, _ = self.policy.begin(self.binding)
        status, selected = admit_candidates(self.policy, self.store, ticket, [two, one])
        self.assertEqual((status, selected), ('accepted', two))
        self.assertEqual(self.store.lookup(two.scope), Watermark(2, two.digest, False))
        collision = self.candidate(2, root='ee'*32)
        ticket, _ = self.policy.begin(self.binding)
        status, selected = admit_candidates(self.policy, self.store, ticket, [collision, two])
        self.assertEqual((status, selected), ('conflict', None))
        self.assertTrue(self.store.lookup(two.scope).conflicted)
        ticket, _ = self.policy.begin(self.binding)
        self.assertEqual(admit_candidates(self.policy, self.store, ticket, [two, collision]), ('conflict', None))
        three = self.candidate(3, root='aa'*32)
        ticket, _ = self.policy.begin(self.binding)
        self.assertEqual(admit_candidates(self.policy, self.store, ticket, [two, three]), ('accepted', three))
        self.assertEqual(self.store.lookup(three.scope), Watermark(3, three.digest, False))

    def test_known_higher_and_mixed_scope_rejected(self):
        one, two = self.candidate(1), self.candidate(2)
        ticket, _ = self.policy.begin(self.binding)
        self.assertEqual(admit_candidates(self.policy, self.store, ticket, [two])[0], 'accepted')
        ticket, _ = self.policy.begin(self.binding)
        self.assertEqual(admit_candidates(self.policy, self.store, ticket, [one]), ('rollback', None))
        with self.assertRaises(ValueError):
            admit_candidates(self.policy, self.store, ticket, [one, replace(two, scope='de'*32)])

    def test_concurrent_snapshots_do_not_regress(self):
        one, two = self.candidate(1), self.candidate(2)
        gate = Barrier(2, timeout=5)
        def work(candidate):
            ticket, _ = self.policy.begin(self.binding)
            gate.wait()
            return admit_candidates(self.policy, self.store, ticket, [candidate])
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(work, item) for item in (one, two)]
            results = [future.result(timeout=5) for future in futures]
        self.assertEqual(results[1][0], 'accepted')
        self.assertIn(results[0][0], ('accepted', 'rollback'))
        self.assertEqual(self.store.lookup(two.scope), Watermark(2, two.digest, False))

    def test_changed_view_never_writes(self):
        one, two = self.candidate(1), self.candidate(2)
        ticket, _ = self.policy.begin(self.binding)
        other = ViewBinding(**(vars(self.binding) | {'target': 'ee'*32}))
        self.policy.approve(other)
        with self.assertRaises(OnlinePolicyError):
            admit_candidates(self.policy, self.store, ticket, [one, two])
        self.assertIsNone(self.store.lookup(one.scope))


if __name__ == '__main__': unittest.main()
