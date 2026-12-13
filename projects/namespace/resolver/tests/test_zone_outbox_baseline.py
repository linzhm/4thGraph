"""A confirmed Zone baseline is persisted with its immutable publication intent."""
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'python'))
from yns_zone_outbox import ZoneOutbox
from test_zone_outbox import CONTRACT, P1, SCOPE, approved, intent


def baseline(sequence=1):
    return {'scope': SCOPE, 'domain': 'pay.mo', 'target': 'd' * 64, 'height': 114,
            'sequence': sequence, 'snapshot_digest': 'e' * 64, 'object_digest': 'f' * 64,
            'size': 123, 'source': 'source'}


def competing_enqueue(path, sequence):
    try:
        ZoneOutbox(path).enqueue(SCOPE, P1, intent(), ['source'], authorize=approved,
                                 baseline=baseline(sequence))
        return True
    except ValueError:
        return False


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'outbox.sqlite'
        self.box = ZoneOutbox.create(self.path)

    def test_restart_preserves_approved_baseline_and_same_id_cannot_change_it(self):
        expected = baseline()
        self.box.enqueue(SCOPE, P1, intent(), ['source'], authorize=approved, baseline=expected)
        expected['sequence'] = 9
        restored = ZoneOutbox(self.path).read_intent(SCOPE, P1)
        self.assertEqual(restored['baseline'], baseline())
        restored['baseline']['sequence'] = 8
        self.assertEqual(self.box.read_intent(SCOPE, P1)['baseline'], baseline())
        self.box.enqueue(SCOPE, P1, intent(), ['source'], authorize=approved, baseline=baseline())
        for changed in (baseline(2), baseline() | {'object_digest': '0' * 64}, None):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.box.enqueue(SCOPE, P1, intent(), ['source'], authorize=approved, baseline=changed)
        seen = []
        def sign(scope, publication, approved_intent):
            seen.append(approved_intent['baseline'])
            return {'sequence': 2}
        self.box.prepare(SCOPE, P1, signer_contract=CONTRACT, authorize=approved, sign=sign, verify=approved)
        self.assertEqual(seen, [baseline()])

    def test_invalid_baselines_do_not_create_intent(self):
        invalid = [baseline() | {'scope': '0' * 64}, baseline() | {'sequence': 0},
                   baseline() | {'height': True}, baseline() | {'size': -1},
                   baseline() | {'source': 'other'}, baseline() | {'target': 'invalid'},
                   baseline() | {'unexpected': 1}]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.box.enqueue(SCOPE, P1, intent(), ['source'], authorize=approved, baseline=value)
        self.assertEqual(self.box.pending()['items'], [])

    def test_failed_destination_write_rolls_back_intent_and_baseline_together(self):
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TRIGGER fail_destination BEFORE INSERT ON deliveries BEGIN SELECT RAISE(ABORT, 'fail'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.box.enqueue(SCOPE, P1, intent(), ['source'], authorize=approved, baseline=baseline())
        with self.assertRaises(KeyError):
            ZoneOutbox(self.path).read_intent(SCOPE, P1)

    def test_different_baselines_for_same_id_cannot_both_win_across_processes(self):
        with ProcessPoolExecutor(2, mp_context=get_context('spawn')) as pool:
            results = list(pool.map(competing_enqueue, [str(self.path)] * 2, (1, 2)))
        self.assertEqual(sum(results), 1)
        self.assertIn(self.box.read_intent(SCOPE, P1)['baseline']['sequence'], (1, 2))


if __name__ == '__main__':
    unittest.main()
