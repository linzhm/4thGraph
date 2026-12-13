"""The regtest worker restart is opt-in, bounded, and cleans up."""
from contextlib import ExitStack, redirect_stderr
from io import StringIO
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'fourthgraph/namespace'))
import role_demo_regtest as runner


class FakeProcess:
    def __init__(self, code): self.code = code
    def poll(self): return self.code


class WorkerSupervisorTests(unittest.TestCase):
    def test_restart_limit_requires_explicit_test_mode(self):
        required = ['--fourthgraph', '/unused', '--native', '/unused', '--zone-manifest', '/unused',
                    '--zone-manifest-sha256', 'unused']
        for extra in (['--worker-restarts', '1'], ['--enable-test-updates', '--worker-restarts', '4'],
                      ['--enable-test-updates', '--worker-restarts', '-1']):
            with self.subTest(extra=extra), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
                runner.main(required + extra)
            self.assertEqual(error.exception.code, 2)

    def test_abnormal_exit_restarts_only_to_configured_limit(self):
        children = [FakeProcess(-9), FakeProcess(-9), FakeProcess(-9)]
        with ExitStack() as stack, patch.object(runner.subprocess, 'Popen', side_effect=children) as start:
            with self.assertRaisesRegex(RuntimeError, 'status -9; worker restarts used 2/2'):
                runner._supervise_worker(stack, ['worker'], [], restart_limit=2)
            self.assertEqual(start.call_count, 3)

    def test_normal_exit_and_read_only_exit_are_not_restarted(self):
        for code, limit in ((0, 3), (-9, 0)):
            with self.subTest(code=code), ExitStack() as stack, patch.object(runner.subprocess, 'Popen', return_value=FakeProcess(code)) as start:
                with self.assertRaisesRegex(RuntimeError, f'backend exited with status {code}'):
                    runner._supervise_worker(stack, ['worker'], [], restart_limit=limit)
                self.assertEqual(start.call_count, 1)

    def test_ctrl_c_cleans_current_worker_without_restarting(self):
        child = FakeProcess(None)
        with ExitStack() as stack, patch.object(runner.subprocess, 'Popen', return_value=child) as start, \
             patch.object(runner, 'sleep', side_effect=KeyboardInterrupt), patch.object(runner, '_stop') as stop:
            with self.assertRaises(runner.DemoStopped):
                runner._supervise_worker(stack, ['worker'], [FakeProcess(None)] * 3, restart_limit=3)
            self.assertEqual(start.call_count, 1)
            stack.close()
            stop.assert_called_once_with(child)


if __name__ == '__main__': unittest.main()
