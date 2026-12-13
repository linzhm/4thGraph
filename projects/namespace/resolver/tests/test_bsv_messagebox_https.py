"""Qualify the HTTPS stdio mailbox against the pinned native MessageBox fixture."""

from base64 import b64encode
from contextlib import ExitStack, closing
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from shutil import which
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
import unittest
from urllib.parse import urlsplit

from bsv_peer_mailbox import PeerMailbox
from test_bsv_operator_tls_update import _local_tls
from test_bsv_peer_operator_regtest import NATIVE_ENV, _process, _rows, _wait, _wallet

SCRIPT = Path(__file__).resolve().parents[1] / "fourthgraph/namespace/overlay/messagebox-https.mjs"
ENV = (*NATIVE_ENV, "YNS_OVERLAY_PACKAGE_DIR")
AUTH = "/.well-known/auth"
APP = {"/listMessages", "/sendMessage", "/acknowledgeMessage"}
REDIRECT_TARGET = "/redirect-target"
LIMIT = 128 * 1024
LIST_RESPONSE_LIMIT = 8 * 1024 * 1024

# Seed the fixture through the ordinary authenticated send API so the server
# decides which opaque rows can be admitted before YNS reads its first page.
OPAQUE_DELIVERIES = """
const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const { createRequire } = require('node:module')
const [packages, origin, identity, walletPath, recipient] = process.argv.slice(1)
const { AuthFetch, PrivateKey, ProtoWallet } = createRequire(packages + '/package.json')('@bsv/sdk')
const auth = new AuthFetch(new ProtoWallet(PrivateKey.fromHex(readFileSync(walletPath, 'utf8').trim())))
async function send() {
  for (let index = 0; index < 4; index++) {
    const messageId = 'opaque-' + index
    const response = await auth.fetch(origin + '/sendMessage', {
      method: 'POST', headers: { 'content-type': 'application/json' }, expectedIdentityKey: identity,
      allowPayments: false, retryCounter: 1, signal: AbortSignal.timeout(3000),
      body: JSON.stringify({ message: {
        recipient, messageBox: 'yns-archive-notices', messageId, body: 'x'.repeat(index === 0 ? 160 * 1024 : 1),
      } }),
    })
    assert.equal(response.status, 200)
    const result = await response.json()
    assert.deepEqual(result.results, [{ recipient, messageId }])
  }
}
send().catch(error => { console.error(error); process.exitCode = 1 })
"""


class MailboxGateway:
    """Forward the local SDK protocol and count the gateway and upstream calls."""

    def __init__(self, stack, context, upstream):
        backend = urlsplit(upstream)
        self.seen = []
        self.forwarded = []
        self.list_response_bytes = []
        self.intercept = {}
        self.delay = {}
        self.hold = {}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(handler):
                path = handler.path
                self.seen.append(path)
                length = int(handler.headers.get("Content-Length", "0"))
                if path not in APP | {AUTH, REDIRECT_TARGET} or not 0 < length <= LIMIT:
                    handler.send_error(400)
                    return
                body = handler.rfile.read(length)
                if delay := self.delay.get(path):
                    sleep(delay)
                if hold := self.hold.get(path):
                    hold.wait(timeout=8)
                    return
                if status := self.intercept.get(path):
                    handler.send_response_only(status)
                    if status == 307:
                        handler.send_header("Location", REDIRECT_TARGET)
                    handler.send_header("Content-Length", "0")
                    handler.end_headers()
                    return
                forwarded = {name: value for name, value in handler.headers.items()
                             if name.lower() == "content-type" or name.lower().startswith("x-bsv-auth-")}
                self.forwarded.append(path)
                limit = LIST_RESPONSE_LIMIT if path == "/listMessages" else LIMIT
                with closing(HTTPConnection(backend.hostname, backend.port, timeout=3)) as connection:
                    connection.request("POST", path, body, forwarded)
                    response = connection.getresponse()
                    entity = response.read(limit + 1)
                if len(entity) > limit:
                    handler.send_error(502)
                    return
                if path == "/listMessages":
                    self.list_response_bytes.append(len(entity))
                handler.send_response_only(response.status)
                for name, value in response.getheaders():
                    if name.lower() == "content-type" or name.lower().startswith("x-bsv-auth-"):
                        handler.send_header(name, value)
                handler.send_header("Content-Length", str(len(entity)))
                handler.end_headers()
                handler.wfile.write(entity)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        stack.callback(server.server_close)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        stack.callback(thread.join, 3)
        stack.callback(server.shutdown)
        self.origin = f"https://localhost:{server.server_port}"

    def clear(self):
        self.seen.clear()
        self.forwarded.clear()
        self.list_response_bytes.clear()


@unittest.skipUnless(all(os.getenv(name) for name in ENV), "requires native MessageBox and pinned Overlay SDK")
class MessageBoxHttpsTest(unittest.TestCase):
    def test_direct_https_identity_encryption_and_delivery(self):
        node = which("node")
        self.assertIsNotNone(node)
        with TemporaryDirectory(prefix="yns-mailbox-https-") as folder, ExitStack() as stack:
            work = Path(folder).resolve()
            identity_file = work / "server.key"
            server_identity = _wallet(identity_file)
            config = work / "server.json"
            config.write_text(json.dumps({
                "bind": "127.0.0.1:0", "dataDir": str(work / "mailbox-data"), "identityKeyFile": str(identity_file),
                "freeBoxes": ["yns-archive-notices"], "corsMode": "disabled", "enableWebSockets": False,
            }))
            server_executable = str(Path(os.environ["YNS_ARCHIVE_NOTICE_MESSAGEBOX_SERVER"]).resolve(strict=True))
            native = str(Path(os.environ["YNS_MESSAGEBOX_ADAPTER"]).resolve(strict=True))
            packages = str(Path(os.environ["YNS_OVERLAY_PACKAGE_DIR"]).resolve(strict=True))
            process, stdout, stderr = _process(stack, work, "server", [server_executable, str(config)],
                                               env={"ENABLE_FIREBASE": "false"})
            ready = _wait(process, lambda: next((row for row in _rows(stdout) if row["status"] == "ready"), None),
                          stdout=stdout, stderr=stderr)
            self.assertEqual(ready["identityKey"], server_identity)
            self.assertRegex(ready["address"], r"^127\.0\.0\.1:[0-9]+$")
            backend = f'http://{ready["address"]}'
            context, ca = _local_tls(work)
            other = work / "other-ca"
            other.mkdir()
            _, wrong_ca = _local_tls(other)
            gateway = MailboxGateway(stack, context, backend)

            a_key, b_key = work / "a.key", work / "b.key"
            a_identity, b_identity = _wallet(a_key), _wallet(b_key)

            def https(wallet, identity, expected=server_identity, trust=ca, origin=gateway.origin):
                return stack.enter_context(closing(PeerMailbox(
                    [node, str(SCRIPT), origin, expected, str(wallet), str(trust), packages], identity,
                )))

            a = https(a_key, a_identity)
            b = stack.enter_context(closing(PeerMailbox([native, backend, server_identity, str(b_key)], b_identity)))
            b_https = https(b_key, b_identity)

            body = b"Node HTTPS to native Rust"
            encoded = b64encode(body).decode()
            sent = a.request("send", recipient=b_identity, body=encoded)
            self.assertEqual(sent["encrypted_bytes"], len(body) + 48)
            a.close()
            dedup = a.request("send", recipient=b_identity, body=encoded)
            self.assertEqual(dedup, {"status": "ok", "mailbox_id": sent["mailbox_id"], "encrypted_bytes": None})
            self.assertEqual(b.request("list", cursor=None)["messages"], [{
                "sender": a_identity, "mailbox_id": sent["mailbox_id"],
                "body": encoded, "encrypted_bytes": sent["encrypted_bytes"],
            }])
            self.assertEqual(b_https.request("ack", mailbox_id=sent["mailbox_id"]), {"status": "ok"})
            self.assertEqual(b.request("list", cursor=None)["messages"], [])

            body = b"Native Rust to Node HTTPS"
            encoded = b64encode(body).decode()
            sent = b.request("send", recipient=a_identity, body=encoded)
            # A retransmission from the same identity through the different
            # adapter must designate the exact stored delivery.
            self.assertEqual(b_https.request("send", recipient=a_identity, body=encoded), {
                "status": "ok", "mailbox_id": sent["mailbox_id"], "encrypted_bytes": None,
            })
            self.assertEqual(a.request("list", cursor=None)["messages"], [{
                "sender": b_identity, "mailbox_id": sent["mailbox_id"],
                "body": encoded, "encrypted_bytes": len(body) + 48,
            }])
            self.assertEqual(a.request("ack", mailbox_id=sent["mailbox_id"]), {"status": "ok"})
            self.assertEqual(a.request("list", cursor=None)["messages"], [])

            gateway.clear()
            with self.assertRaises(OSError):
                https(a_key, a_identity, expected=b_identity).request("list", cursor=None)
            self.assertEqual((gateway.seen, gateway.forwarded), ([AUTH], [AUTH]))

            gateway.clear()
            with self.assertRaises(OSError):
                https(a_key, a_identity, trust=wrong_ca).request("list", cursor=None)
            self.assertEqual((gateway.seen, gateway.forwarded), ([], []))

            gateway.clear()
            with self.assertRaises(OSError):
                https(a_key, a_identity, origin=gateway.origin.replace("localhost", "127.0.0.1")).request(
                    "list", cursor=None,
                )
            self.assertEqual((gateway.seen, gateway.forwarded), ([], []))

            for path in ("/listMessages", AUTH):
                with self.subTest(redirect=path):
                    gateway.clear()
                    gateway.intercept[path] = 307
                    try:
                        mailbox = a if path in APP else https(a_key, a_identity)
                        with self.assertRaises(OSError):
                            mailbox.request("list", cursor=None)
                        self.assertEqual((gateway.seen, gateway.forwarded), ([path], []))
                    finally:
                        del gateway.intercept[path]

            gateway.clear()
            self.assertEqual(a.request("list", cursor=None)["messages"], [])
            gateway.clear()
            gateway.intercept["/listMessages"] = 401
            with self.assertRaises(OSError):
                a.request("list", cursor=None)
            self.assertEqual((gateway.seen, gateway.forwarded), (["/listMessages"], []))
            del gateway.intercept["/listMessages"]

            gateway.clear()
            gateway.delay[AUTH] = 2
            release = gateway.hold["/listMessages"] = Event()
            started = monotonic()
            try:
                with self.assertRaises(OSError):
                    https(a_key, a_identity).request("list", cursor=None)
                self.assertLess(monotonic() - started, 7)
                self.assertEqual((gateway.seen, gateway.forwarded), ([AUTH, "/listMessages"], [AUTH]))
            finally:
                release.set()
                gateway.delay.clear()
                gateway.hold.clear()

            gateway.clear()
            with self.assertRaises(OSError):
                a.request("send", recipient=b_identity, body=b64encode(b"x" * 8193).decode())
            self.assertEqual((gateway.seen, gateway.forwarded), ([], []))

            gateway.clear()
            unsafe = work / "unsafe.key"
            unsafe.write_bytes(a_key.read_bytes())
            unsafe.chmod(0o644)
            with self.assertRaises(OSError):
                https(unsafe, a_identity).request("list", cursor=None)
            self.assertEqual((gateway.seen, gateway.forwarded), ([], []))

            subprocess.run([node, "-e", OPAQUE_DELIVERIES, packages, backend, server_identity, str(b_key), a_identity],
                           env={}, check=True, capture_output=True, timeout=15)
            body = b"YNS delivery after the opaque page"
            encoded = b64encode(body).decode()
            sent = b.request("send", recipient=a_identity, body=encoded)

            page = a.request("list", cursor=None)
            self.assertEqual(page, {"status": "ok", "messages": [], "cursor": "4"})
            self.assertGreater(gateway.list_response_bytes[0], LIMIT)
            following = a.request("list", cursor=page["cursor"])
            self.assertEqual(following, {"status": "ok", "messages": [{
                "sender": b_identity, "mailbox_id": sent["mailbox_id"],
                "body": encoded, "encrypted_bytes": len(body) + 48,
            }], "cursor": None})
            self.assertEqual(a.request("ack", mailbox_id=sent["mailbox_id"]), {"status": "ok"})
            # Filtering is read-only. The opaque rows still determine the
            # server's raw nextOffset after the YNS delivery was removed.
            self.assertEqual(a.request("list", cursor=None), {"status": "ok", "messages": [], "cursor": None})
