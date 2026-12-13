import sys
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fourthgraph" / "namespace"))

from role_demo_live_session import LiveRoleSession
from role_demo_update import PreviewStale


QUERY = {"name": "api.pay.mo", "kind": "A"}
TRANSFER = {"role": "holder", "action": "transfer", "target": "a" * 64, "control_outpoint": "b" * 64 + ":0"}


def demo(read):
    return SimpleNamespace(binding=SimpleNamespace(target=TRANSFER["target"]), apply=read,
                           state=lambda: {"capabilities": {"holder": ["inspect"]}})


class LiveRoleSessionTests(unittest.TestCase):
    def test_auction_receipt_is_published_only_with_active_view(self):
        session = LiveRoleSession(QUERY)
        receipt = {"domains": ["mo", "pay.mo"]}
        session.present(demo(lambda _: {}), "current", TRANSFER["control_outpoint"], wasm_auction=receipt)
        self.assertEqual(session.state()["wasm_auction"], receipt)
        self.assertEqual(session.apply(TRANSFER)["status"], "pending")
        self.assertNotIn("wasm_auction", session.state())
        session.fail(ValueError("the approved view could not be presented"))
        self.assertNotIn("wasm_auction", session.state())

    def test_started_lookup_cannot_complete_with_a_retired_view(self):
        session = LiveRoleSession(QUERY)
        started, finish = Event(), Event()
        responses = []

        def read(_request):
            started.set()
            if not finish.wait(timeout=2):
                raise TimeoutError("lookup test was not released")
            return {"status": "record", "value": "192.0.2.48"}

        session.present(demo(read), "current", TRANSFER["control_outpoint"])
        worker = Thread(target=lambda: responses.append(session.apply({"role": "visitor", "action": "resolve"})))
        worker.start()
        try:
            self.assertTrue(started.wait(timeout=2))
            self.assertEqual(session.apply(TRANSFER)["status"], "pending")
        finally:
            finish.set()
            worker.join(timeout=3)
        self.assertFalse(worker.is_alive())
        self.assertEqual([result["status"] for result in responses], ["evidence_unavailable"])

    def test_confirmed_transfer_with_incomplete_handoff_remains_unavailable(self):
        session = LiveRoleSession(QUERY)
        session.present(demo(lambda _: self.fail("retired view supplied a read")), "current",
                        TRANSFER["control_outpoint"])
        session.apply(TRANSFER)
        self.assertEqual(session.next_action(), {"role": "holder", "action": "transfer"})
        session.confirm_transfer()
        session.fail(ValueError("provider did not admit the successor"))
        state = session.state()
        self.assertEqual(state["live"]["status"], "failed")
        self.assertTrue(state["live"]["transfer_confirmed"])
        self.assertIsNone(state["view"])
        self.assertIsNone(state["live"]["control_outpoint"])
        self.assertTrue(all(not actions for actions in state["capabilities"].values()))
        self.assertEqual(session.apply({"role": "visitor", "action": "resolve"})["status"], "evidence_unavailable")
        with self.assertRaises(PreviewStale):
            session.apply(TRANSFER)


if __name__ == "__main__":
    unittest.main()
