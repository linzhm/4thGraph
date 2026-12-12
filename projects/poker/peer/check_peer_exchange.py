"""Check the fixed Poker roster against a recording peer adapter."""

import socket
import unittest

from mesh import Mesh
from peer_exchange import PeerExchange
from room import confirm_room


class RecordingExchange(PeerExchange):
    def __init__(self, seat, seat_count, connected):
        super().__init__(seat, seat_count)
        self.connected = set(connected)
        self.messages = []
        self.replies = {}

    def connected_seats(self):
        return self.connected

    def send(self, peer, kind, value):
        self.messages.append(("send", peer, kind, value))

    def receive(self, peer, kind):
        self.messages.append(("receive", peer, kind))
        return self.replies[peer, kind]


class PeerExchangeTests(unittest.TestCase):
    def test_full_two_seat_roster_exchanges_in_wire_order(self):
        first = RecordingExchange(0, 2, {1})
        second = RecordingExchange(1, 2, {0})
        self.assertEqual(tuple(first.ready_peers()), (1,))
        self.assertEqual(tuple(second.ready_peers()), (0,))
        first.replies.update({(1, "share"): "from-1", (1, "confirm"): "same"})
        second.replies.update({(0, "share"): "from-0", (0, "round"): {"sequence": 1}})

        self.assertEqual(first.exchange("share", lambda peer: f"0-to-{peer}"), {1: "from-1"})
        self.assertEqual(second.exchange("share", lambda peer: f"1-to-{peer}"), {0: "from-0"})
        self.assertEqual(first.broadcast("round", 0, {"sequence": 1}), {"sequence": 1})
        self.assertEqual(second.broadcast("round", 0), {"sequence": 1})
        first.agree("confirm", "same")

        self.assertEqual(first.messages, [
            ("send", 1, "share", "0-to-1"), ("receive", 1, "share"),
            ("send", 1, "round", {"sequence": 1}),
            ("send", 1, "confirm", "same"), ("receive", 1, "confirm"),
        ])
        self.assertEqual(second.messages, [
            ("receive", 0, "share"), ("send", 0, "share", "1-to-0"),
            ("receive", 0, "round"),
        ])

    def test_partial_six_seat_roster_stops_all_operations_before_io(self):
        partial = RecordingExchange(0, 6, {1, 2, 3, 4})

        def must_not_build(_):
            self.fail("partial roster evaluated the outbound value")

        cases = (
            ("ready", partial.ready_peers),
            ("room confirmation", lambda: confirm_room(partial, {"seat_order": list(range(6))}, None, None)),
            ("agree", lambda: partial.agree("confirm", "terms")),
            ("broadcast as sender", lambda: partial.broadcast("room", 0, "terms")),
            ("broadcast as receiver", lambda: partial.broadcast("room", 1)),
            ("exchange", lambda: partial.exchange("share", must_not_build)),
        )
        for name, invoke in cases:
            with self.subTest(operation=name):
                with self.assertRaisesRegex(ValueError, r"^room requires every invited peer connection$"):
                    invoke()
                self.assertEqual(partial.messages, [])

    def test_disconnect_between_agreements_stops_before_io(self):
        peer = RecordingExchange(0, 2, {1})
        peer.replies[1, "room"] = "agreed"
        peer.agree("room", "agreed")
        completed = [("send", 1, "room", "agreed"), ("receive", 1, "room")]
        self.assertEqual(peer.messages, completed)

        peer.connected.remove(1)
        with self.assertRaisesRegex(ValueError, r"^room requires every invited peer connection$"):
            peer.agree("next", "still-agreed")
        self.assertEqual(peer.messages, completed)

    def test_closing_the_tls_adapter_clears_its_ready_seats(self):
        mesh = Mesh.__new__(Mesh)
        PeerExchange.__init__(mesh, 0, 2)
        local, other = socket.socketpair()
        with local, other:
            mesh.peers = {1: local}
            self.assertEqual(mesh.ready_peers(), (1,))
            mesh.close()
            self.assertEqual(local.fileno(), -1)
            with self.assertRaisesRegex(ValueError, r"^room requires every invited peer connection$"):
                mesh.ready_peers()


if __name__ == "__main__":
    unittest.main()
