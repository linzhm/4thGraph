"""Ensure the real smoke never leaves an unresponsive history child behind."""
import multiprocessing
import signal
import unittest

import smoke_supersession_regtest as smoke


def ignore_terminate(ready):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    ready.set()
    while True:
        signal.pause()


class SmokeCleanupTests(unittest.TestCase):
    def test_stubborn_child_is_killed_and_reaped(self):
        ctx = multiprocessing.get_context('spawn')
        ready = ctx.Event()
        process = ctx.Process(target=ignore_terminate, args=(ready,))
        process.start()
        try:
            self.assertTrue(ready.wait(10))
            smoke.stop_history_child(process, timeout=0.2)
            self.assertFalse(process.is_alive())
            self.assertEqual(process.exitcode, -signal.SIGKILL)
        finally:
            if process.is_alive():
                process.kill()
            process.join(5)

    def test_signal_is_deferred_until_a_safe_checkpoint(self):
        original = smoke._stop_requested
        try:
            smoke._stop_requested = False
            smoke.request_stop(signal.SIGTERM, None)
            with self.assertRaises(smoke.StopRequested):
                smoke.checkpoint()
        finally:
            smoke._stop_requested = original


if __name__ == '__main__': unittest.main()
