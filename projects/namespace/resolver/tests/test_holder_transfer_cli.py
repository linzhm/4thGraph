"""Approval and stop boundaries for the isolated holder handoff driver."""
from contextlib import ExitStack
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest import mock
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "fourthgraph/namespace"))
import holder_transfer_regtest as driver
import replay_transfer_regtest as node_fixture
import role_demo_regtest as demo_fixture


class HolderTransferApprovalTests(unittest.TestCase):
    def test_only_exact_candidate_can_be_approved(self):
        candidate = {"candidate_id": "a" * 64, "unsigned_tx": "01"}
        commands = iter([
            {"role": "holder", "action": "approve", "candidate_id": "b" * 64},
            {"role": "holder", "action": "approve", "candidate_id": "a" * 64},
        ])
        events = []
        with patch.object(driver, "_read", side_effect=lambda: next(commands)), \
             patch.object(driver, "_emit", side_effect=events.append):
            result = driver._approve("transfer", candidate)
        self.assertEqual(result, candidate["candidate_id"])
        self.assertEqual([event["event"] for event in events], ["candidate", "rejected", "approved"])
        self.assertEqual(events[0]["candidate"], candidate)

    def test_decline_stops_before_approval(self):
        candidate = {"candidate_id": "a" * 64, "unsigned_tx": "01"}
        events = []
        with patch.object(driver, "_read", return_value={"role": "holder", "action": "decline"}), \
             patch.object(driver, "_emit", side_effect=events.append), \
             self.assertRaises(driver.FixtureStopped):
            driver._approve("transfer", candidate)
        self.assertEqual([event["event"] for event in events], ["candidate"])

    def test_interrupted_node_start_still_attempts_named_cleanup(self):
        names, calls = [], []
        def invoke(*args):
            calls.append(args)
            if args[1] == "run":
                raise KeyboardInterrupt()
            raise subprocess.CalledProcessError(1, args)
        with patch.object(node_fixture, "_run", side_effect=invoke), self.assertRaises(KeyboardInterrupt):
            with node_fixture._node(Path("/isolated-fixture"), on_name=names.append):
                self.fail("an interrupted startup cannot yield")
        self.assertEqual(len(names), 1)
        self.assertEqual(calls[-1], ("container", "stop", names[0]))

    def test_auxiliary_processes_do_not_inherit_interactive_input(self):
        with patch.object(node_fixture.subprocess, "run", return_value=SimpleNamespace(stdout="ok")) as run:
            self.assertEqual(node_fixture._run("container", "list"), "ok")
        self.assertEqual(run.call_args.kwargs["stdin"], subprocess.DEVNULL)

        process = mock.Mock()
        process.poll.side_effect = [None, 0]
        connection = mock.MagicMock()
        with TemporaryDirectory() as directory, ExitStack() as stack, \
             patch.object(demo_fixture, "_available_port", return_value=12345), \
             patch.object(demo_fixture.socket, "create_connection", return_value=connection), \
             patch.object(demo_fixture.subprocess, "Popen", return_value=process) as popen:
            demo_fixture._host(stack, Path(directory) / "provider", {})
        self.assertEqual(popen.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_each_action_copies_then_clears_traffic_including_error(self):
        traffic, events, rows = driver._ActionTraffic({}), [], []
        class Demo:
            def state(self):
                return {}
            def apply(self, command):
                self_test.assertEqual((traffic.rows, traffic.attempts), ([], 0))
                row = {"request_bytes": command["n"]}
                rows.append(row)
                traffic.rows.append(row)
                traffic.attempts += 1
                if command["n"] == 40:
                    raise ValueError("fixture failure")
                return {"status": "record"}
        self_test = self
        commands = iter([*({"n": n} for n in range(100)), {"action": "stop"}])
        authority = SimpleNamespace(control_outpoint="old:0", owner_hash160="a" * 40,
                                    zone_root="b" * 64, effective_expiry_height=200)
        def emit(event):
            self.assertEqual((traffic.rows, traffic.attempts), ([], 0))
            events.append(event)
        with patch.object(driver, "_read", side_effect=lambda: next(commands)), \
             patch.object(driver, "_emit", side_effect=emit), self.assertRaises(driver.FixtureStopped):
            driver._stage_loop(Demo(), "before_child_transfer", authority, traffic, {})
        results = [event for event in events if event["event"] == "result"]
        self.assertEqual(len(results), 100)
        self.assertEqual(results[40]["status"], "error")
        self.assertEqual([event["traffic"][0]["request_bytes"] for event in results], list(range(100)))
        rows[0]["request_bytes"] = -1
        self.assertEqual(results[0]["traffic"][0]["request_bytes"], 0)

    def test_unexpected_exception_also_clears_action_traffic(self):
        traffic = driver._ActionTraffic({})
        class Demo:
            def state(self):
                return {}
            def apply(self, command):
                traffic.rows.append({"request_bytes": 4})
                traffic.attempts += 1
                raise RuntimeError("unexpected")
        authority = SimpleNamespace(control_outpoint="old:0", owner_hash160="a" * 40,
                                    zone_root="b" * 64, effective_expiry_height=200)
        with patch.object(driver, "_read", return_value={"role": "visitor", "action": "resolve"}), \
             patch.object(driver, "_emit"), self.assertRaisesRegex(RuntimeError, "unexpected"):
            driver._stage_loop(Demo(), "before_child_transfer", authority, traffic, {})
        self.assertEqual((traffic.rows, traffic.attempts), ([], 0))

    def test_per_action_transport_limit_stops_before_an_extra_request(self):
        lookup = mock.Mock(return_value={"requestBytes": 1, "responseBytes": 2})
        transport = driver._ActionTraffic({"https://one.example": "http://127.0.0.1:1"}, lookup=lookup)
        question = {"service": "ls_yns_signed_zone_v1", "query": {"operation": "record"}}
        for _ in range(driver.MAX_ACTION_REQUESTS):
            transport("http://127.0.0.1:1", question)
        with self.assertRaisesRegex(ValueError, "per-action lookup count"):
            transport("http://127.0.0.1:1", question)
        self.assertEqual(lookup.call_count, driver.MAX_ACTION_REQUESTS)
        self.assertEqual(len(transport.rows), driver.MAX_ACTION_REQUESTS)
        self.assertEqual(transport.attempts, driver.MAX_ACTION_REQUESTS)

    def test_failed_lookups_also_count_toward_per_action_limit(self):
        lookup = mock.Mock(side_effect=OSError("offline"))
        transport = driver._ActionTraffic({"https://one.example": "http://127.0.0.1:1"}, lookup=lookup)
        question = {"service": "ls_yns_signed_zone_v1", "query": {"operation": "record"}}
        for _ in range(driver.MAX_ACTION_REQUESTS):
            with self.assertRaises(OSError):
                transport("http://127.0.0.1:1", question)
        with self.assertRaisesRegex(ValueError, "per-action lookup count"):
            transport("http://127.0.0.1:1", question)
        self.assertEqual(lookup.call_count, driver.MAX_ACTION_REQUESTS)
        self.assertEqual(transport.rows, [])


if __name__ == "__main__":
    unittest.main()
