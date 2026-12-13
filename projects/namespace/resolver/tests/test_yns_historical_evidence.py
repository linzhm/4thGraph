"""Detached historical evidence: real signatures, synthetic chain/SMT verifier."""
from pathlib import Path
import subprocess
import sys
from unittest import TestCase
from unittest.mock import patch

import test_yns_online_admission as fixture
import bsv_self_verifying_lookup as historical
import bsv_offchain_resolution as record_history
from yns_offchain_watermark import Watermark
from yns_offchain_wire import sign_snapshot


class HistoricalEvidenceTests(TestCase):
    setUp = fixture.AdmissionTests.setUp
    candidate = fixture.AdmissionTests.candidate

    def packet(self, sequence=2):
        snapshot = sign_snapshot(self.auth, zone_root='cc'*32, sequence=sequence, not_before=110,
                                 not_after=130, ttl=10, agent_key=self.agent)
        return {'authorization': self.auth, 'snapshot': snapshot,
                'proof': {'root': 'cc'*32, 'value': '192.0.2.1'}}

    def config(self):
        return {'view': {'target': self.head.target, 'height': self.head.height},
                'manifest': 'test-only', 'manifest_sha256': 'ab'*32}

    def verify(self, raw):
        with patch.object(historical, 'verify_fixed_slot_authority', return_value=self.head):
            return historical.verify_historical_evidence(self.config(), raw, apex='pay.mo',
                    name='api.pay.mo', kind='A', time_low=111, time_high=111)

    def test_historical_verification_neither_reads_nor_updates_online_watermark(self):
        newer = self.candidate(3)
        self.assertEqual(self.store.observe(newer.scope, newer.sequence, newer.digest), 'accepted')
        before = self.store.lookup(newer.scope)
        raw = historical.make_evidence({'route': 'fixture'}, self.packet(2))
        answer = self.verify(raw)
        self.assertEqual((answer['status'], answer['sequence'], answer['value']), ('record', 2, '192.0.2.1'))
        self.assertEqual(answer['verification_scope'], 'historical')
        self.assertEqual(answer['snapshot_existence_at_time'], 'not_proven')
        self.assertNotIn('ttl', answer)
        self.assertEqual(self.store.lookup(newer.scope), before)
        self.assertEqual(before, Watermark(newer.sequence, newer.digest, False))

    def test_malformed_or_tampered_packet_does_not_touch_watermark(self):
        raw = historical.make_evidence({}, self.packet() | {'unexpected': True})
        with self.assertRaisesRegex(ValueError, 'signed record evidence'):
            self.verify(raw)
        packet = self.packet()
        packet['proof']['root'] = 'dd'*32
        with self.assertRaisesRegex(ValueError, 'record proof mismatch'):
            self.verify(historical.make_evidence({}, packet))
        self.assertIsNone(self.store.lookup(self.candidate(2).scope))

    def test_python_record_history_labels_signed_results_without_ttl_or_watermark_writes(self):
        newer = self.candidate(3)
        self.assertEqual(self.store.observe(newer.scope, newer.sequence, newer.digest), 'accepted')
        before = self.store.lookup(newer.scope)
        with patch.object(record_history, 'verify_authority', return_value=self.head):
            result = record_history.verify_historical_record(
                None, 'pay.mo', 'api.pay.mo', 'A', {}, target=self.head.target,
                height=self.head.height, time_low=111, time_high=111, signed_packet=self.packet(2))
        self.assertEqual(result['verification_scope'], 'historical')
        self.assertEqual(result['snapshot_existence_at_time'], 'not_proven')
        self.assertEqual(result['snapshot_sequence'], 2)
        self.assertNotIn('ttl', result)
        self.assertEqual(self.store.lookup(newer.scope), before)

    def test_cli_is_explicitly_historical_and_has_no_online_store_argument(self):
        script = Path(__file__).resolve().parents[1] / 'fourthgraph/namespace/bsv_self_verifying_lookup.py'
        completed = subprocess.run([sys.executable, str(script), '--help'], check=True,
                                   capture_output=True, text=True)
        self.assertIn('historical', completed.stdout.lower())
        self.assertNotIn('--watermarks', completed.stdout)
        self.assertFalse(hasattr(historical, 'verify_evidence'))

    def test_maintenance_cli_has_explicit_pure_historical_command(self):
        script = Path(__file__).resolve().parents[1] / 'fourthgraph/namespace/bsv_offchain_resolution.py'
        command = [sys.executable, str(script)]
        history = subprocess.run(command + ['verify-historical', '--help'], check=True,
                                 capture_output=True, text=True)
        self.assertNotIn('--watermarks', history.stdout)
        old = subprocess.run(command + ['verify', '--help'], capture_output=True, text=True)
        self.assertNotEqual(old.returncode, 0)
        for operation in ('publish', 'import', 'prove'):
            with self.subTest(operation=operation):
                help_result = subprocess.run(command + [operation, '--help'], check=True,
                                             capture_output=True, text=True)
                self.assertIn('--watermarks', help_result.stdout)


if __name__ == '__main__':
    import unittest; unittest.main()
