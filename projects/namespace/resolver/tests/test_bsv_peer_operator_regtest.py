"""Exercise unattended Lease notice recovery with a native MessageBox adapter."""

from base64 import b64decode
from contextlib import ExitStack, closing
from functools import partial
from hashlib import sha256
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from research.prepare_operator_www_fixture import NEW_VALUE, QUERY, prepare_fixture
from test_bsv_direct_overlay_recovery_regtest import _applied_anchor, _wait_event
from test_bsv_operator_tls_update import ENV as FIXTURE_ENV
from test_bsv_signed_overlay_regtest import MIRROR, OLD, _host, _stop, _submit, approved_policy

from bsv_mosaic_yns_client import YnsClient
from bsv_peer_chain_event import DirectChainEventVerifier
from bsv_peer_event_inbox import PeerEventInbox, direct_peer_scope
from bsv_signed_overlay_client import loopback_lookup
from bsv_signed_zone_discovery import NSCache
from bsv_zone_io import json_bytes, save_atomic
from yns_cache import CachePolicy
from yns_offchain_watermark import SnapshotWatermarks


ROOT = Path(__file__).resolve().parents[1]
OPERATOR = ROOT / "fourthgraph" / "namespace" / "bsv_peer_operator.py"
NATIVE_ENV = ("YNS_MESSAGEBOX_ADAPTER", "YNS_ARCHIVE_NOTICE_MESSAGEBOX_SERVER")


def _wallet(path):
    key = ec.generate_private_key(ec.SECP256K1())
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as stream:
        stream.write(f"{key.private_numbers().private_value:064x}\n")
    return key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint,
    ).hex()


def _process(stack, directory, label, command, *, env=None):
    stdout, stderr = (directory / f"{label}.{suffix}" for suffix in ("stdout", "stderr"))
    with stdout.open("wb") as log, stderr.open("wb") as error:
        child = subprocess.Popen(command, stdout=log, stderr=error, env=env, stdin=subprocess.DEVNULL)
    stack.callback(_stop, child)
    return child, stdout, stderr


def _rows(path):
    return [json.loads(line) for line in path.read_bytes().split(b"\n")[:-1] if line.startswith(b"{")]


def _wait(process, action, *, stdout, stderr, timeout=25):
    deadline = monotonic() + timeout
    while process.poll() is None and monotonic() < deadline:
        if result := action():
            return result
        sleep(0.05)
    raise AssertionError(f"expected progress from the owned fixture process\n"
                         f"{stdout.read_text(errors='replace')[-2400:]}\n"
                         f"{stderr.read_text(errors='replace')[-2400:]}")


def _delivery(db, sender, recipient, message_id):
    if not db.is_file():
        return None
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        return conn.execute(
            """SELECT object_digest, receipt FROM peer_event_deliveries
               WHERE sender = ? AND recipient = ? AND message_id = ?""",
            (sender, recipient, message_id),
        ).fetchone()


def _archive(stack, directory, requested):
    directory.mkdir()

    class Handler(SimpleHTTPRequestHandler):
        def do_GET(self):
            requested.append(self.path)
            super().do_GET()

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=directory))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    stack.callback(server.server_close)
    stack.callback(thread.join, 5)
    stack.callback(server.shutdown)
    return f"http://127.0.0.1:{server.server_port}"


@unittest.skipUnless(all(os.getenv(key) for key in (*FIXTURE_ENV, *NATIVE_ENV)),
                     "requires pinned native MessageBox, Overlay and www.mo regtest fixtures")
class PeerOperatorRegtest(unittest.TestCase):
    def test_native_worker_recovers_after_restart_before_update_approval(self):
        fixture, view_sha, evidence_sha, checkout, manifest, manifest_sha, _ = (
            os.environ[key] for key in FIXTURE_ENV
        )
        wasm = SimpleNamespace(manifest=Path(manifest), manifest_sha256=manifest_sha)
        configs, chains, leases, update, events = prepare_fixture(Path(fixture), wasm, checkout, view_sha, evidence_sha)

        with TemporaryDirectory(prefix="yns-native-peer-operator-") as directory, ExitStack() as stack:
            work = Path(directory)
            server_key = work / "mailbox.key"
            server_identity = _wallet(server_key)
            settings = work / "mailbox.json"
            settings.write_bytes(json_bytes({
                "bind": "127.0.0.1:0", "dataDir": str(work / "mailbox-data"),
                "identityKeyFile": str(server_key), "freeBoxes": ["yns-archive-notices"],
                "corsMode": "disabled", "enableWebSockets": False,
            }))
            executable = str(Path(os.environ["YNS_ARCHIVE_NOTICE_MESSAGEBOX_SERVER"]).resolve(strict=True))
            mailbox, server_log, server_error = _process(
                stack, work, "mailbox", [executable, str(settings)], env={"ENABLE_FIREBASE": "false"},
            )
            server = _wait(mailbox, lambda: next((row for row in _rows(server_log) if row["status"] == "ready"), None),
                           stdout=server_log, stderr=server_error)
            self.assertEqual(server["identityKey"], server_identity)
            self.assertTrue(server["address"].startswith("127.0.0.1:"))
            adapter = str(Path(os.environ["YNS_MESSAGEBOX_ADAPTER"]).resolve(strict=True))
            worker_env = {key: value for key, value in os.environ.items()
                          if key.lower() not in {"http_proxy", "https_proxy", "all_proxy", "no_proxy"}}

            source_key, receiver_key = (work / filename for filename in ("source.key", "receiver.key"))
            sender, receiver = _wallet(source_key), _wallet(receiver_key)
            self.assertNotEqual(sender, receiver)
            source_mailbox, receiver_mailbox = (
                [adapter, f'http://{server["address"]}', server_identity, str(key)]
                for key in (source_key, receiver_key)
            )
            sent_requests, received_requests = [], []
            source_archive, receiver_archive = work / "source-archive", work / "receiver-archive"
            source_url = _archive(stack, source_archive, sent_requests)
            receiver_url = _archive(stack, receiver_archive, received_requests)

            old_view, new_view = (chains[branch]["view"] for branch in ("old", "new"))
            source_dir, receiver_dir = work / "source-overlay", work / "receiver-overlay"
            source, source_endpoint = _host(stack, source_dir, configs["new"])
            _wait(source, lambda: next((row for row in _rows(source_dir / "host.stdout")
                                        if row.get("status") == "ready"), None),
                  stdout=source_dir / "host.stdout", stderr=source_dir / "host.stderr")
            route = configs["new"]["payload"]["route"]
            self.assertEqual(_submit(source_endpoint, b64decode(route["beef_b64"], validate=True).hex())["outputsToAdmit"],
                             [leases["new"]["lease_outpoint"]["vout"]])

            old_approval, receiver_stage = work / "receiver-view.json", work / "receiver-stage.json"
            save_atomic(old_approval, json_bytes(old_view))
            with patch.dict(os.environ, YNS_OVERLAY_RECOVERY_VIEW=str(old_approval),
                            YNS_OVERLAY_RECOVERY_STAGE=str(receiver_stage)):
                host, endpoint = _host(stack, receiver_dir, configs["old"])
            host_log, host_error = receiver_dir / "host.stdout", receiver_dir / "host.stderr"
            _wait(host, lambda: next((row for row in _rows(host_log) if row.get("status") == "ready"), None),
                  stdout=host_log, stderr=host_error)
            old_lease = leases["old"]["lease_outpoint"]
            self.assertEqual(_applied_anchor(receiver_dir / "overlay.sqlite",
                                             f'{old_lease["txid"]}:{old_lease["vout"]}'),
                             (1, old_view["height"], old_view["target"]))

            source_approval = work / "source-view.json"
            save_atomic(source_approval, json_bytes(new_view))
            route_sources = work / "routes.json"
            route_sources.write_bytes(json_bytes({MIRROR: source_endpoint}))

            def operator_config(label, provider_dir, approval, identity, peers, archive, mailbox_command):
                config = work / f"{label}-operator.json"
                config.write_bytes(json_bytes({
                    "provider": str((provider_dir / "provider.json").relative_to(work)),
                    "stage": f"{label}-stage.json", "approval": approval.name,
                    "database": f"{label}-events.sqlite", "archive": archive.name,
                    "route_sources": route_sources.name, "identity": identity,
                    "peers": peers, "mailbox": mailbox_command,
                }))
                return config

            publishing = operator_config("source", source_dir, source_approval, sender,
                                         {receiver: receiver_url}, source_archive, source_mailbox)
            receiving = operator_config("receiver", receiver_dir, old_approval, receiver,
                                        {sender: source_url}, receiver_archive, receiver_mailbox)
            source_db, receiver_db = (work / f"{label}-events.sqlite" for label in ("source", "receiver"))

            PeerEventInbox(receiver_db, wasm, scope=direct_peer_scope(chains["old"], "mo"), identity=receiver,
                           peers=[sender], verifier=DirectChainEventVerifier(chains["old"]))
            with closing(sqlite3.connect(receiver_db)) as database, database:
                database.execute("""CREATE TRIGGER reject_stage BEFORE INSERT ON peer_event_deliveries
                                  BEGIN SELECT RAISE(ABORT, 'injected stage write failure'); END""")

            def serve(label, config, identity, *, poll_interval="300"):
                command = [sys.executable, "-B", str(OPERATOR), str(config), "serve",
                           "--interval", "0.5", "--poll-interval", poll_interval, "--resend-interval", "300"]
                child, stdout, stderr = _process(stack, work, label, command, env=worker_env)
                ready = _wait(child, lambda: next((row for row in _rows(stdout) if row.get("status") == "ready"), None),
                              stdout=stdout, stderr=stderr)
                self.assertEqual(ready["identity"], identity)
                return child, stdout, stderr

            def mailbox_page():
                listing = subprocess.run(receiver_mailbox, input=b'{"op":"list","cursor":null}\n',
                                         capture_output=True, timeout=15, env=worker_env)
                self.assertEqual(listing.returncode, 0, listing.stderr.decode(errors="replace"))
                ready, page = map(json.loads, listing.stdout.splitlines())
                self.assertEqual(ready["identity"], receiver)
                self.assertEqual(page["status"], "ok")
                self.assertIsNone(page["cursor"])
                return page["messages"]

            event_file = work / "update-event.json"
            event_file.write_bytes(json_bytes(events["update"]))
            queued = subprocess.run(
                [sys.executable, "-B", str(OPERATOR), str(publishing), "queue", str(event_file),
                 "--recipient", receiver],
                capture_output=True, timeout=30, env=worker_env,
            )
            self.assertEqual(queued.returncode, 0, queued.stderr.decode(errors="replace"))
            source_worker, source_log, source_error = serve("source-first", publishing, sender)
            receiver_worker, receiver_log, receiver_error = serve("receiver-first", receiving, receiver)
            raw_file, = _wait(source_worker, lambda: tuple(path for path in source_archive.iterdir()
                                                           if len(path.name) == 64),
                               stdout=source_log, stderr=source_error)
            message_id = raw_file.name
            self.assertEqual(sha256(raw_file.read_bytes()).hexdigest(), message_id)

            _wait(receiver_worker, lambda: next((row for row in _rows(receiver_log)
                                                if row.get("status") == "tick"
                                                and "injected stage write failure" in json.dumps(row)), None),
                  stdout=receiver_log, stderr=receiver_error)
            self.assertIsNone(_delivery(receiver_db, sender, receiver, message_id))
            pending, = mailbox_page()
            self.assertEqual(pending["sender"], sender)
            with closing(sqlite3.connect(receiver_db)) as database, database:
                database.execute("DROP TRIGGER reject_stage")
            staged = _wait(
                receiver_worker,
                lambda: next((item for row in _rows(receiver_log) if row.get("status") == "tick"
                              for item in row["mailbox"]["received"] if item["status"] == "staged"), None),
                stdout=receiver_log, stderr=receiver_error,
            )
            self.assertEqual(_delivery(receiver_db, sender, receiver, message_id), (None, None))
            self.assertEqual(sent_requests, [])
            self.assertFalse(receiver_stage.exists())

            # Cut the sender before restarting the receiver. The separate SDK
            # session checks that MessageBox already received a transport ACK.
            _stop(source_worker)
            self.assertEqual(mailbox_page(), [])
            _stop(receiver_worker)
            self.assertEqual(_delivery(receiver_db, sender, receiver, message_id), (None, None))

            receiver_worker, receiver_log, receiver_error = serve("receiver-restarted", receiving, receiver)
            _wait(receiver_worker, lambda: next((row for row in _rows(receiver_log)
                                                if row.get("status") == "tick"), None),
                  stdout=receiver_log, stderr=receiver_error)
            self.assertEqual(sent_requests, [])
            save_atomic(old_approval, json_bytes(new_view))
            admitted = _wait(
                receiver_worker,
                lambda: next((row for row in _rows(receiver_log) if row.get("status") == "tick"
                              and (row.get("recovery") or {}).get("status") == "staged"), None),
                stdout=receiver_log, stderr=receiver_error,
            )
            self.assertIn({"sender": sender, "message_id": message_id, "status": "admitted"},
                          admitted["notifications"])
            self.assertEqual(admitted["recovery"]["target"], new_view["target"])
            self.assertEqual(sent_requests, [f"/{message_id}"])
            self.assertEqual(received_requests, [])
            _wait_event(host, host_log, host_error, status="view_activated", target=new_view["target"])
            point = leases["new"]["lease_outpoint"]
            outpoint = f'{point["txid"]}:{point["vout"]}'
            self.assertEqual(_applied_anchor(receiver_dir / "overlay.sqlite", outpoint),
                             (1, update["height"], update["block_hash"]))

            receiver_object, receiver_receipt = _delivery(receiver_db, sender, receiver, message_id)
            self.assertIsNotNone(receiver_object)
            self.assertIsNotNone(receiver_receipt)
            self.assertIsNone(_delivery(source_db, sender, receiver, message_id)[1])
            source_worker, source_log, source_error = serve("source-restarted", publishing, sender)

            def applied_receipt():
                delivery = _delivery(source_db, sender, receiver, message_id)
                return None if delivery is None else delivery[1]

            source_receipt = _wait(source_worker, applied_receipt, stdout=source_log, stderr=source_error)
            self.assertEqual(source_receipt, receiver_receipt)
            self.assertEqual(sent_requests, [f"/{message_id}"])

            def check_cold(endpoint, label):
                client = YnsClient(wasm, send=lambda _, question: loopback_lookup(endpoint, question),
                                   allowed_origins=[OLD], ns_cache=NSCache(),
                                   watermarks=SnapshotWatermarks(work / f"{label}-cold.sqlite"),
                                   cache_policy=CachePolicy(600, 5, 600), online_policy=approved_policy(chains["new"]))
                answer = client.resolve(QUERY, chain_config=chains["new"])
                self.assertEqual(answer["status"], "record", answer)
                self.assertEqual((answer["value"], answer["target"], answer["control_outpoint"]),
                                 (NEW_VALUE, new_view["target"], outpoint))

            check_cold(endpoint, "notification")

            # Start a separate managed Overlay with no staged notices and the
            # same real mailbox endpoint after its native listener has stopped.
            _stop(receiver_worker)
            _stop(source_worker)
            _stop(mailbox)
            port = int(server["address"].rsplit(":", 1)[1])
            with self.assertRaises(ConnectionRefusedError):
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    self.fail("the isolated MessageBox listener is still running")
            polling_dir = work / "polling-overlay"
            polling_approval, polling_stage = work / "polling-view.json", work / "polling-stage.json"
            save_atomic(polling_approval, json_bytes(old_view))
            with patch.dict(os.environ, YNS_OVERLAY_RECOVERY_VIEW=str(polling_approval),
                            YNS_OVERLAY_RECOVERY_STAGE=str(polling_stage)):
                polling_host, polling_endpoint = _host(stack, polling_dir, configs["old"])
            polling_host_log, polling_host_error = polling_dir / "host.stdout", polling_dir / "host.stderr"
            _wait(polling_host, lambda: next((row for row in _rows(polling_host_log)
                                            if row.get("status") == "ready"), None),
                  stdout=polling_host_log, stderr=polling_host_error)
            polling_config = operator_config("polling", polling_dir, polling_approval, receiver,
                                              {sender: source_url}, receiver_archive, receiver_mailbox)
            polling, polling_log, polling_error = serve("polling", polling_config, receiver, poll_interval="1")

            def failed_mailbox_tick(status):
                return next((row for row in _rows(polling_log) if row.get("status") == "tick"
                             and row["mailbox"].get("error")
                             and (row.get("recovery") or {}).get("status") == status), None)

            _wait(polling, lambda: failed_mailbox_tick("already_active"), stdout=polling_log, stderr=polling_error)
            save_atomic(polling_approval, json_bytes(new_view))
            recovered = _wait(polling, lambda: failed_mailbox_tick("staged"),
                              stdout=polling_log, stderr=polling_error)
            self.assertEqual(recovered["notifications"], [])
            self.assertEqual(recovered["receipts"], [])
            self.assertEqual(recovered["recovery"]["target"], new_view["target"])
            self.assertEqual(recovered["recovery"]["route"]["origin"], MIRROR)
            self.assertEqual(sent_requests, [f"/{message_id}"])
            _wait_event(polling_host, polling_host_log, polling_host_error,
                        status="view_activated", target=new_view["target"])
            self.assertEqual(_applied_anchor(polling_dir / "overlay.sqlite", outpoint),
                             (1, update["height"], update["block_hash"]))
            check_cold(polling_endpoint, "polling")

            if report := os.getenv("YNS_PEER_OPERATOR_REPORT"):
                receipt, = admitted["receipts"]
                counters = {
                    "scope": "local native MessageBox and Overlay HTTP body measurements",
                    "fixture_view_sha256": view_sha,
                    "fixture_evidence_sha256": evidence_sha,
                    "target": new_view["target"],
                    "height": new_view["height"],
                    "notice_recovery": {
                        "notice_body_bytes": staged["body_bytes"],
                        "notice_ciphertext_bytes": staged["encrypted_bytes"],
                        "receipt_body_bytes": receipt["body_bytes"],
                        "receipt_ciphertext_bytes": receipt["encrypted_bytes"],
                        "event_fetches": 1,
                        "event_body_bytes": raw_file.stat().st_size,
                        "route_response_bytes": admitted["recovery"]["route"]["response_bytes"],
                    },
                    "polling_without_mailbox": {
                        "event_fetches": 0,
                        "event_body_bytes": 0,
                        "route_response_bytes": recovered["recovery"]["route"]["response_bytes"],
                    },
                }
                with Path(report).open("xb") as output:
                    output.write(json_bytes(counters) + b"\n")
