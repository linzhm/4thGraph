"""Conditional signed Zone allocation against a caller-supplied head."""
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from multiprocessing import get_context
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest

from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'python'))
from yns_offchain_signer import SnapshotSigner
from yns_offchain_wire import (SignedZoneTimeError, compressed_public_key, make_policy, public_key_hash160,
                               sign_authorization, verify_authorization, verify_signed_zone)


def key(n): return ec.derive_private_key(n, ec.SECP256K1())


def prepare_process(path, fields, publication_id, root, baseline):
    return SnapshotSigner(path).prepare(**(fields | {'publication_id': publication_id, 'zone_root': root}),
                                        agent_key=key(2), baseline=baseline)


class ConditionalSignerTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'signer.db'
        self.signer = SnapshotSigner.create(self.path)
        self.owner, self.agent = key(1), key(2)
        self.context = {'network': 'aa'*32, 'namespace_root': {'txid': '01'*32, 'vout': 0},
                        'zone': 'pay.mo', 'child_root': {'txid': '02'*32, 'vout': 0},
                        'child_round': '00'*32, 'rules': 'bb'*32, 'outpoint': {'txid': '03'*32, 'vout': 0}}
        self.policy = make_policy(agent_pubkey=compressed_public_key(self.agent), not_before=100,
                                  policy_not_after=200, max_record_lifetime=30, max_advertised_ttl=10,
                                  record_types=['A'])
        self.auth = sign_authorization(self.policy, self.context, self.owner)
        self.owner_hash = public_key_hash160(compressed_public_key(self.owner))
        self.scope = verify_authorization(self.policy, self.context, self.owner_hash, self.auth)['scope']
        self.fields = {'policy_value': self.policy, 'context': self.context, 'owner_hash160': self.owner_hash,
                       'authorization': self.auth, 'not_before': 110, 'not_after': 130, 'ttl': 10,
                       'time_low': 111, 'time_high': 112}
        self.empty = {'scope': self.scope, 'sequence': 0, 'snapshot_digest': None}

    def prepare(self, publication_id, root, baseline=None, **override):
        return self.signer.prepare(**(self.fields | override), publication_id=publication_id, zone_root=root,
                                   agent_key=self.agent, baseline=baseline)

    def head(self, snapshot):
        checked = verify_signed_zone(self.policy, self.context, self.owner_hash, self.auth, snapshot,
                                     kind='A', time_low=111, time_high=112)
        return {k: checked[k] for k in ('scope', 'sequence', 'snapshot_digest')}

    def test_empty_baseline_and_protocol_digest(self):
        first = self.prepare('01'*16, 'aa'*32, self.empty)
        self.assertEqual(first['body']['sequence'], 1)
        baseline = self.head(first)
        second = self.prepare('02'*16, 'bb'*32, baseline)
        self.assertEqual(second['body']['sequence'], 2)
        with self.assertRaisesRegex(ValueError, 'does not match'):
            self.prepare('03'*16, 'cc'*32, baseline)
        third = self.prepare('03'*16, 'cc'*32, self.head(second))
        self.assertEqual(third['body']['sequence'], 3)

    def test_retry_same_id_and_intent_even_after_head_moves(self):
        first = self.prepare('01'*16, 'aa'*32, self.empty)
        second = self.prepare('02'*16, 'bb'*32, self.head(first))
        self.assertEqual(self.prepare('01'*16, 'aa'*32, self.empty), first)
        with self.assertRaisesRegex(ValueError, 'different snapshot intent'):
            self.prepare('01'*16, 'ee'*32, self.empty)
        self.assertEqual(self.prepare('03'*16, 'cc'*32, self.head(second))['body']['sequence'], 3)

    def test_strict_baseline_shape_and_scope(self):
        bad = [self.empty | {'scope': '00'*32}, self.empty | {'sequence': True},
               self.empty | {'sequence': 0, 'snapshot_digest': '00'*32},
               self.empty | {'sequence': 1}, self.empty | {'sequence': -1}, self.empty | {'extra': 1}]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.prepare('01'*16, 'aa'*32, value)
        self.assertEqual(self.prepare('01'*16, 'aa'*32, self.empty)['body']['sequence'], 1)

    def test_fence_and_expiry_still_apply(self):
        first = self.prepare('01'*16, 'aa'*32, self.empty)
        receipt = self.signer.fence(self.policy, self.context, self.owner_hash, self.auth,
                                    publication_id='01'*16, agent_key=self.agent)
        self.assertEqual(receipt['signed_sequence'], 1)
        with self.assertRaisesRegex(ValueError, 'fenced'):
            self.prepare('01'*16, 'aa'*32, self.empty)
        with self.assertRaises(SignedZoneTimeError):
            self.prepare('02'*16, 'bb'*32, self.head(first), time_low=130, time_high=130)
        self.assertEqual(self.prepare('02'*16, 'bb'*32, self.head(first))['body']['sequence'], 2)

    def test_expired_previous_snapshot_is_still_valid_historical_head(self):
        first = self.prepare('01'*16, 'aa'*32, self.empty)
        second = self.prepare('02'*16, 'bb'*32, self.head(first), not_before=130, not_after=150,
                              time_low=131, time_high=132)
        self.assertEqual(second['body']['sequence'], 2)

    def test_two_processes_cannot_sign_different_successors_of_same_head(self):
        first = self.prepare('01'*16, 'aa'*32, self.empty)
        baseline = self.head(first)
        with ProcessPoolExecutor(2, mp_context=get_context('spawn')) as pool:
            jobs = [pool.submit(prepare_process, self.path, self.fields, op, zone, baseline)
                    for op, zone in (('02'*16, 'bb'*32), ('03'*16, 'cc'*32))]
            accepted, rejected = [], []
            for job in jobs:
                try: accepted.append(job.result(timeout=15))
                except ValueError as error: rejected.append(str(error))
        self.assertEqual((len(accepted), len(rejected)), (1, 1))
        self.assertIn('baseline does not match', rejected[0])
        self.assertEqual(accepted[0]['body']['sequence'], 2)
        self.assertEqual(self.prepare('04'*16, 'dd'*32, self.head(accepted[0]))['body']['sequence'], 3)

    def test_two_process_retries_return_the_exact_same_snapshot(self):
        with ProcessPoolExecutor(2, mp_context=get_context('spawn')) as pool:
            jobs = [pool.submit(prepare_process, self.path, self.fields, '01'*16, 'aa'*32, self.empty)
                    for _ in range(2)]
            snapshots = [job.result(timeout=15) for job in jobs]
        self.assertEqual(snapshots[0], snapshots[1])
        self.assertEqual(snapshots[0]['body']['sequence'], 1)
        self.assertEqual(self.prepare('02'*16, 'bb'*32, self.head(snapshots[0]))['body']['sequence'], 2)

    def test_old_or_corrupt_database_does_not_create_state(self):
        missing = self.path.with_name('old.db')
        with sqlite3.connect(missing) as db:
            db.execute('CREATE TABLE signed_zone_publications (scope BLOB, sequence INTEGER)')
        with self.assertRaises(sqlite3.DatabaseError):
            SnapshotSigner(missing).prepare(**self.fields, publication_id='01'*16, zone_root='aa'*32,
                                            baseline=self.empty, agent_key=self.agent)
        with closing(sqlite3.connect(missing)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM signed_zone_publications').fetchone()[0], 0)

    def test_corrupt_latest_snapshot_cannot_be_used_as_a_baseline(self):
        first = self.prepare('01'*16, 'aa'*32, self.empty)
        baseline = self.head(first)
        with sqlite3.connect(self.path) as db:
            original = db.execute('SELECT snapshot FROM signed_zone_publications').fetchone()[0]
            db.execute('UPDATE signed_zone_publications SET snapshot=?', (b'{}',))
        with self.assertRaises((ValueError, KeyError, TypeError)):
            self.prepare('02'*16, 'bb'*32, baseline)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM signed_zone_publications').fetchone()[0], 1)
            db.execute('UPDATE signed_zone_publications SET snapshot=?', (original,))
        self.assertEqual(self.prepare('02'*16, 'bb'*32, baseline)['body']['sequence'], 2)


if __name__ == '__main__': unittest.main()
