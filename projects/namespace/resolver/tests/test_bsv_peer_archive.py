"""Local regression for the peer archive's whole-request deadline."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
import unittest
from unittest.mock import patch

from bsv_peer_archive import fetch_event


class PeerArchiveTest(unittest.TestCase):
    def test_deadline_covers_waiting_for_response_headers(self):
        requested = Event()
        release = Event()

        class Archive(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                requested.set()
                release.wait(10)

        with ThreadingHTTPServer(("127.0.0.1", 0), Archive) as server:
            serving = Thread(target=server.serve_forever, daemon=True)
            serving.start()
            try:
                endpoint = f"http://127.0.0.1:{server.server_port}/event"
                with patch("bsv_peer_archive._REQUEST_SECONDS", 1):
                    with self.assertRaisesRegex(TimeoutError, "event request deadline"):
                        fetch_event(endpoint, None, 8)
                self.assertTrue(requested.is_set())
            finally:
                release.set()
                server.shutdown()
                serving.join()
