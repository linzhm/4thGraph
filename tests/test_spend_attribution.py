"""Explicit ranges, accounting, baseline identity and unmapped cases."""
import unittest
from fourthgraph.benchmark.attribution import compare, ranges


class AttributionTests(unittest.TestCase):
    def test_ranges_and_no_double_count(self):
        result = ranges(b'abcdef', [('guard', 0, 2), ('compute', 2, 5)])
        self.assertEqual(result['bytes'], 6)
        self.assertEqual(result['unmapped'], [{'start': 5, 'end': 6, 'bytes': 1}])
        self.assertEqual(result['components']['compute']['bytes'], 3)
        self.assertIn('do not add', result['accounting'])
        for declaration in ([('a', 0, 3), ('b', 2, 4)], [('a', 0, 1), ('a', 2, 3)],
                            [('a', -1, 2)], [('a', 0, 7)], [('a', 1, 1)]):
            with self.subTest(declaration=declaration), self.assertRaises(ValueError):
                ranges(b'abcdef', declaration)

    def test_deltas_require_same_fixture_and_named_role(self):
        def row(identity, components, ledger):
            return {'fixture':'square', 'case_id': identity, 'lock': {'components': components}, 'ledger': ledger}
        before = row('same', {'guard': {'bytes':2}, 'old-only': {'bytes':1}}, {'bundle.total':10})
        after = row('same', {'guard': {'bytes':3}, 'new-only': {'bytes':2}}, {'bundle.total':13, 'proof':1})
        result = compare(after, before)
        self.assertEqual(result['components']['guard']['bytes_delta'], 1)
        self.assertEqual(result['components']['new-only']['status'], 'unmapped')
        self.assertIsNone(result['components']['new-only']['bytes_delta'])
        self.assertIsNone(result['components']['old-only']['bytes_delta'])
        self.assertIsNone(result['totals']['proof'])
        self.assertEqual(result['totals']['bundle.total'], 3)
        self.assertEqual(compare(after, None)['status'], 'baseline_unavailable')
        with self.assertRaisesRegex(ValueError, 'fixture case'):
            compare(row('different', {}, {}), before)
        wrong_fixture = dict(after, fixture='other')
        with self.assertRaisesRegex(ValueError, 'fixture case'):
            compare(wrong_fixture, before)

class SpendFixtureAttributionTests(unittest.TestCase):
    def setUp(self):
        try:
            from fourthgraph.benchmark.spend_fixture import spend_profile
            from fourthgraph.benchmark.fixtures import FIXTURES
            spend_profile(FIXTURES['square'])
        except (ImportError, ValueError):
            self.skipTest('requires pinned chain-gang')
        self.request = {'fixture': 'square', 'evaluation': 'spend', 'plans': [{}, {'passes': ['stack']}]}

    def test_real_fixture_ledger_and_replay(self):
        from fourthgraph.benchmark.experiment import build_pinned_plan, next_request, pin_candidate, run
        report = run({**self.request, 'attribution': True})
        original = run(self.request)
        self.assertEqual(report['ranking'], original['ranking'])
        self.assertEqual([r['test']['status'] for r in report['candidates']], ['passed', 'passed'])
        for row in report['candidates']:
            self.assertEqual((row['test']['spend']['accepted'], row['test']['spend']['rejected']), (11, 11))
            for case in row['test']['spend']['cases']:
                a, ledger = case['attribution'], case['attribution']['ledger']
                self.assertEqual(ledger['funding.total'], ledger['funding.lock'] +
                                 ledger['funding.lock_length_prefix'] + ledger['funding.other_serialized'])
                self.assertEqual(ledger['settlement.total'], ledger['settlement.witness'] +
                                 ledger['settlement.witness_length_prefix'] + ledger['settlement.other_serialized'])
                self.assertEqual(ledger['bundle.total'], ledger['funding.total'] + ledger['settlement.total'])
                self.assertFalse(a['lock']['unmapped'])
        replay = run(report['request'], replaying=True)
        self.assertEqual(report['run_id'], replay['run_id'])
        self.assertEqual(report['candidates'][1]['attribution_comparison'][0]['components']['lock.formula']['bytes_delta'], -3)
        self.assertTrue(next_request(report)['attribution'])
        plan = pin_candidate(report, report['ranking'][0])
        self.assertEqual(build_pinned_plan(plan)['artifact']['script_sha256'], plan['expected']['sha256'])

    def test_missing_baseline_measurement_is_explicit(self):
        from fourthgraph.benchmark.experiment import next_request, run
        parent = run(self.request)
        follow_up = run({**next_request(parent), 'attribution': True}, parent)
        for row in follow_up['candidates']:
            comparisons = row['attribution_comparison']
            self.assertTrue(comparisons)
            self.assertTrue(all(case['status'] == 'baseline_unavailable' for case in comparisons))

    def test_attribution_requires_spend_and_boolean(self):
        from fourthgraph.benchmark.experiment import run
        for change in ({'evaluation': 'formula', 'attribution': True}, {'attribution': 1}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'attribution'):
                run({**self.request, **change})


if __name__ == '__main__':
    unittest.main()
