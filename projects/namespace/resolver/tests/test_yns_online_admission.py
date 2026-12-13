"""Real Zone signatures/SQLite, synthetic authority and record-path verifier."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import sys
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric import ec

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'python'), str(ROOT / 'fourthgraph/namespace')]
from bsv_offchain_resolution import check_signed_lookup
from bsv_offchain_authority import Authority
from bsv_online_admission import admit_one, authority_binding
from yns_offchain_watermark import SnapshotWatermarks, Watermark
from yns_offchain_wire import compressed_public_key, make_policy, public_key_hash160, sign_authorization, sign_snapshot
from yns_online_policy import OnlinePolicy, OnlinePolicyError, PostAdmissionUncertain, ViewBinding


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = SnapshotWatermarks(Path(self.tmp.name) / 'marks.sqlite')
        self.owner, self.agent = [ec.derive_private_key(i, ec.SECP256K1()) for i in (1, 2)]
        self.context = {'network': 'aa'*32, 'namespace_root': {'txid': '01'*32, 'vout': 0},
                        'zone': 'pay.mo', 'child_root': {'txid': '02'*32, 'vout': 0},
                        'child_round': '00'*32, 'rules': 'bb'*32, 'outpoint': {'txid': '03'*32, 'vout': 0}}
        self.zone_policy = make_policy(agent_pubkey=compressed_public_key(self.agent), not_before=100,
                                      policy_not_after=200, max_record_lifetime=30, max_advertised_ttl=10,
                                      record_types=['A'])
        self.auth = sign_authorization(self.zone_policy, self.context, self.owner)
        self.head = Authority(domain='pay.mo', chain=self.context['network'], _namespace_root=('01'*32, 0),
                    _child_root=('02'*32, 0), round_id='00'*32, rules=self.context['rules'],
                    _outpoint=('03'*32, 0), _parent_outpoint=('04'*32, 0), zone_root='99'*32,
                    policy_value=self.zone_policy, owner_hash160=public_key_hash160(compressed_public_key(self.owner)),
                    target='ef'*32, height=114, effective_expiry_height=200)
        self.tick, self.utc = 0.0, 111.0
        self.policy = OnlinePolicy(clock=lambda: self.tick, utc=lambda: (self.utc, self.utc),
                                   max_view_age=10, max_utc_width=1, clock_slack=1)
        self.binding = authority_binding(self.head)
        self.policy.approve(self.binding)
        def fake_wasm(_config, command, *, root, key, proof):
            if command != 'verify_zone_record' or root != proof['root'] or key != {'relative': 'api', 'kind': 'A'}:
                raise ValueError('synthetic record proof mismatch')
            return {'value': proof['value']}
        self.patcher = patch('bsv_offchain_resolution._wasm', side_effect=fake_wasm)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def candidate(self, sequence, *, root='cc'*32, value='192.0.2.1', not_after=130):
        snapshot = sign_snapshot(self.auth, zone_root=root, sequence=sequence, not_before=110,
                                 not_after=not_after, ttl=10, agent_key=self.agent)
        return check_signed_lookup(None, self.head, 'api.pay.mo', 'A', authorization=self.auth,
                                   snapshot=snapshot, proof={'root': root, 'value': value},
                                   time_low=111, time_high=111, clock=lambda: 0)

    def test_check_is_pure_and_guarded_admission_advances(self):
        candidate = self.candidate(2)
        self.assertIsNone(self.store.lookup(candidate.scope))
        ticket, _ = self.policy.begin(self.binding)
        self.assertEqual(admit_one(self.policy, self.store, ticket, candidate), 'accepted')
        self.assertEqual(self.store.lookup(candidate.scope), Watermark(2, candidate.digest, False))

    def test_view_switch_between_verification_and_admission_does_not_write(self):
        ticket, _ = self.policy.begin(self.binding)
        checked = self.candidate(2)
        ready, resume = Barrier(2, timeout=5), Barrier(2, timeout=5)
        def work():
            ready.wait(); resume.wait()
            return admit_one(self.policy, self.store, ticket, checked)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(work)
            ready.wait()
            other = ViewBinding(**(vars(self.binding) | {'target': 'ee'*32}))
            self.policy.approve(other)
            resume.wait()
            with self.assertRaises(OnlinePolicyError): future.result(timeout=5)
        self.assertIsNone(self.store.lookup(checked.scope))

    def test_concurrent_candidates_never_regress_and_conflict_is_durable(self):
        older, newer = self.candidate(2), self.candidate(3, root='dd'*32)
        barrier = Barrier(2, timeout=5)
        def submit(candidate):
            ticket, _ = self.policy.begin(self.binding)
            barrier.wait()
            return admit_one(self.policy, self.store, ticket, candidate)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = [f.result(timeout=5) for f in [pool.submit(submit, older), pool.submit(submit, newer)]]
        self.assertIn(outcomes[0], ('accepted', 'rollback'))
        self.assertEqual(outcomes[1], 'accepted')
        self.assertEqual(self.store.lookup(newer.scope), Watermark(3, newer.digest, False))
        collision = self.candidate(3, root='ee'*32)
        ticket, _ = self.policy.begin(self.binding)
        self.assertEqual(admit_one(self.policy, self.store, ticket, collision), 'conflict')
        self.assertTrue(self.store.lookup(newer.scope).conflicted)

    def test_expiry_during_transaction_rolls_back_watermark(self):
        candidate = self.candidate(2)
        ticket, _ = self.policy.begin(self.binding)
        original = self.store._read
        def after_lock(*args):
            result = original(*args)
            self.tick += 10
            self.utc += 10
            return result
        with patch.object(self.store, '_read', side_effect=after_lock):
            with self.assertRaises(OnlinePolicyError): admit_one(self.policy, self.store, ticket, candidate)
        self.assertIsNone(self.store.lookup(candidate.scope))

    def test_reentrant_view_change_inside_transaction_rolls_back_even_if_suppressed(self):
        candidate = self.candidate(2)
        ticket, _ = self.policy.begin(self.binding)
        original = self.store._read
        def after_lock(*args):
            result = original(*args)
            try:
                self.policy.revoke()
            except OnlinePolicyError:
                pass
            return result
        with patch.object(self.store, '_read', side_effect=after_lock):
            with self.assertRaises(OnlinePolicyError): admit_one(self.policy, self.store, ticket, candidate)
        self.assertIsNone(self.store.lookup(candidate.scope))

    def test_failed_final_guard_does_not_commit_conflict_quarantine(self):
        original, collision = self.candidate(2), self.candidate(2, root='dd'*32)
        ticket, _ = self.policy.begin(self.binding)
        self.assertEqual(admit_one(self.policy, self.store, ticket, original), 'accepted')
        ticket, _ = self.policy.begin(self.binding)
        lookup = self.store._read
        def after_lock(*args):
            result = lookup(*args)
            self.tick += 10
            self.utc += 10
            return result
        with patch.object(self.store, '_read', side_effect=after_lock):
            with self.assertRaises(OnlinePolicyError): admit_one(self.policy, self.store, ticket, collision)
        self.assertEqual(self.store.lookup(original.scope), Watermark(2, original.digest, False))

    def test_expiry_during_actual_sqlite_commit_never_returns_success(self):
        candidate = self.candidate(2)
        ticket, _ = self.policy.begin(self.binding)
        owner = self
        class DelayedCommit(sqlite3.Connection):
            def __exit__(connection, kind, value, traceback):
                if kind is None:
                    owner.tick += 10
                    owner.utc += 10
                return super().__exit__(kind, value, traceback)
        def connect():
            return sqlite3.connect(self.store.path, timeout=10, factory=DelayedCommit)
        with patch.object(self.store, '_connect', side_effect=connect):
            with self.assertRaises(PostAdmissionUncertain) as caught:
                admit_one(self.policy, self.store, ticket, candidate)
        self.assertEqual(caught.exception.ordering_status, 'accepted')
        # A post-commit rejection cannot roll back an already committed observation.
        self.assertEqual(self.store.lookup(candidate.scope), Watermark(2, candidate.digest, False))

    def test_signed_expiry_during_actual_commit_also_refuses_success(self):
        candidate = self.candidate(2, not_after=112)
        ticket, _ = self.policy.begin(self.binding)
        owner = self
        class DelayedCommit(sqlite3.Connection):
            def __exit__(connection, kind, value, traceback):
                if kind is None:
                    owner.tick += 1
                    owner.utc += 1
                return super().__exit__(kind, value, traceback)
        with patch.object(self.store, '_connect',
                          side_effect=lambda: sqlite3.connect(self.store.path, factory=DelayedCommit)):
            with self.assertRaises(PostAdmissionUncertain): admit_one(self.policy, self.store, ticket, candidate)
        self.assertEqual(self.store.lookup(candidate.scope), Watermark(2, candidate.digest, False))

    def test_final_signed_expiry_and_wrong_authority_do_not_write(self):
        candidate = self.candidate(2, not_after=112)
        ticket, _ = self.policy.begin(self.binding)
        wrong = replace(candidate, authority=replace(self.head, target='ee'*32))
        with self.assertRaises(OnlinePolicyError): admit_one(self.policy, self.store, ticket, wrong)
        self.tick += 1; self.utc += 1
        with self.assertRaises(OnlinePolicyError): admit_one(self.policy, self.store, ticket, candidate)
        self.assertIsNone(self.store.lookup(candidate.scope))


if __name__ == '__main__': unittest.main()
