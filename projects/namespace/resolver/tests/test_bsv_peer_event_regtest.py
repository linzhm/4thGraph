"""Replay confirmed Lease notices through native MessageBox and BRC-24.

Transactions and views are retained BSV regtest exports. MessageBox and
Overlay processes use local endpoints and test keys.
"""

from contextlib import ExitStack, closing
from hashlib import sha256
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from urllib.request import urlopen

from test_bsv_direct_online_regtest import _view_prefix
from test_bsv_signed_direct_delegation_regtest import APEX, ENV, QUERY, RUNNER
from test_bsv_signed_overlay_regtest import MIRROR, _host, _key, _submit, approved_policy
from test_bsv_signed_overlay_transfer_regtest import _reload
from messagebox_fixture import local_messagebox

from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES, direct_verify
from bsv_mosaic_yns_client import YnsClient
from bsv_offchain_resolution import sign_records
from bsv_signed_overlay_backend import SignedOverlayBackend
from bsv_signed_overlay_client import SERVICE, loopback_lookup
from bsv_signed_zone_discovery import NSCache
from yns_cache import CachePolicy
from yns_offchain_watermark import SnapshotWatermarks
from yns_offchain_wire import sign_authorization


MAILBOX = ("YNS_ARCHIVE_NOTICE_MESSAGEBOX_HARNESS", "YNS_ARCHIVE_NOTICE_MESSAGEBOX_SERVER")
ALTERNATE = ("YNS_PEER_EVENT_ALTERNATE_DIR", "YNS_PEER_EVENT_ALTERNATE_VIEW_SHA256")


def _point(event):
    raw = bytes.fromhex(event["transaction_hex"])
    return {"txid": sha256(sha256(raw).digest()).digest()[::-1].hex(), "vout": 0}


def _approved_export(directory, digest):
    directory = Path(directory)
    raw_view = (directory / "view.json").read_bytes()
    if sha256(raw_view).hexdigest() != digest:
        raise ValueError("view does not match the independently approved digest")
    view = json.loads(raw_view)
    archive = json.loads((directory / "evidence.json").read_bytes())
    if any(archive[key] != value for key, value in view.items() if key != "schema"):
        raise ValueError("archived events do not match the approved view metadata")
    return view, archive["events"]


def _archive_fetcher(stack, directory):
    """Provide an independent loopback archive of exact event bytes."""
    directory.mkdir()

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=directory, **kwargs)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    stack.callback(server.server_close)
    stack.callback(worker.join, 5)
    stack.callback(server.shutdown)

    def fetch(digest, size):
        with urlopen(f"http://127.0.0.1:{server.server_port}/{digest}", timeout=5) as response:
            return response.read(size + 1)

    return fetch


@unittest.skipUnless(all(os.getenv(name) for name in (*ENV, *MAILBOX)),
                     "requires approved regtest export, pinned WASM and Overlay, and native MessageBox binaries")
class PeerEventRegtest(unittest.TestCase):
    def test_renewal_transfer_and_exact_mailbox_receipts(self):
        from bsv_peer_btp import decode_frame, open_peer_message
        from bsv_peer_chain_event import DirectChainEventVerifier
        from bsv_peer_event_inbox import PeerEventInbox, direct_peer_scope
        from bsv_zone_io import WasmSession

        fixture, digest, checkout, manifest, manifest_digest, _ = map(os.environ.__getitem__, ENV)
        view, events = _approved_export(fixture, digest)
        wasm = SimpleNamespace(manifest=Path(manifest), manifest_sha256=manifest_digest)

        def chain(phase, source_view=view):
            return {"profile": DIRECT_PROFILE, "chain": source_view["genesis"], "rules": DIRECT_RULES,
                    "root_outpoint": source_view["root_outpoint"], "fourthgraph": checkout,
                    "view": _view_prefix(source_view, phase)}

        with TemporaryDirectory(prefix="yns-peer-event-") as directory_name, ExitStack() as stack:
            work = Path(directory_name)
            box = stack.enter_context(local_messagebox(*map(os.environ.__getitem__, MAILBOX), work))
            peers = box.identities
            archive = work / "third-archive"
            fetch = _archive_fetcher(stack, archive)

            def inbox(role, phase, source_view=view):
                config = chain(phase, source_view)
                peer = "mirror" if role == "source" else "source"
                return PeerEventInbox(work / f"{role}.sqlite", wasm, scope=direct_peer_scope(config, APEX),
                                      identity=peers[role], peers=[peers[peer]],
                                      verifier=DirectChainEventVerifier(config))

            def provider(phase):
                admission = work / f"{phase}.beef"
                result = subprocess.run(
                    [sys.executable, str(RUNNER), "pack", "--phase", phase, "--checkout", checkout,
                     "--evidence", str(Path(fixture) / "evidence.json"),
                     "--approved-view", str(Path(fixture) / "view.json"), "--view-sha256", digest,
                     "--admission-out", str(admission)],
                    check=True, capture_output=True, timeout=90)
                payload = json.loads(result.stdout)
                route_config = chain(phase)
                route_config.pop("fourthgraph")
                return (route_config | {"domain": "mo", **QUERY, "payload": payload, "zone_store": {
                    "fourthgraph": checkout, "manifest": manifest, "manifest_sha256": manifest_digest,
                    "store": "signed-zone.sqlite", "time_low": 1004, "time_high": 1004,
                }}), admission.read_bytes().hex()

            overlay = work / "overlay"
            config, admission = provider("delegated")
            process, endpoint = _host(stack, overlay, config)
            self.assertEqual(_submit(endpoint, admission)["outputsToAdmit"], [0])

            def publish(phase, owner_key, value, step):
                config, admission = provider(phase)
                target = config["view"]["target"]
                pending_route = {"service": SERVICE, "query": {"domain": "mo", "operation": "route", **QUERY,
                                                                 "authority_profile": DIRECT_PROFILE,
                                                                 "target": target, "height": config["view"]["height"]}}
                self.assertEqual(loopback_lookup(endpoint, pending_route)["outputs"], [])
                _reload(process, overlay, config, status="view_activated", target=target)
                self.assertEqual(_submit(endpoint, admission)["outputsToAdmit"], [0])
                backend = SignedOverlayBackend(config, overlay)
                authority = backend.authority
                authorization = sign_authorization(authority.policy_value, authority.context, _key(owner_key))
                records = [{"key": {"relative": "api", "kind": "A"}, "value": value}]
                snapshot = sign_records(wasm, APEX, authority.policy_value, authorization, records,
                                        sequence=1, not_before=1001, not_after=1020, ttl=15, agent_key=_key(14))
                signed = {"authorization": authorization, "snapshot": snapshot, "records": records}
                self.assertEqual(backend.run("import", {"archive": signed})["status"], "accepted")
                client = YnsClient(wasm, send=lambda _, question: loopback_lookup(endpoint, question),
                                   allowed_origins=[MIRROR], ns_cache=NSCache(),
                                   watermarks=SnapshotWatermarks(work / f"{phase}-resolver.sqlite"),
                                   cache_policy=CachePolicy(30, 5, 30), online_policy=approved_policy(config))
                answer = client.resolve(QUERY, chain_config=chain(phase))
                point = _point(events[step])
                self.assertEqual((answer["status"], answer["value"], answer["target"], answer["control_outpoint"]),
                                 ("record", value, target, f"{point['txid']}:{point['vout']}"))
                return answer

            traffic = {}
            announcements = {}

            def deliver(source, receiver, event, *, restart=False):
                message = source.queue(event, peers["mirror"])
                mailbox_id = box.send("source", "mirror", message)
                delivery, = box.receive("mirror")
                self.assertEqual((delivery.sender, delivery.mailbox_id, delivery.body),
                                 (peers["source"], mailbox_id, message))
                staged = receiver.stage(delivery.body, authenticated_sender=delivery.sender)
                if restart:
                    box.restart()
                    again, = box.receive("mirror")
                    self.assertEqual(again, delivery)
                    self.assertEqual(receiver.stage(again.body, authenticated_sender=again.sender), staged)
                box.acknowledge("mirror", mailbox_id)
                self.assertEqual(tuple(box.receive("mirror")), ())

                message_id = staged["message_id"]
                with WasmSession(wasm.manifest, wasm.manifest_sha256) as session:
                    reference = decode_frame(open_peer_message(session, message), "event-ref")["body"]
                event_size = reference["payload_bytes"]
                self.assertEqual(reference["message_id"], message_id)
                self.assertGreater(event_size, len(bytes.fromhex(event["transaction_hex"])))
                # Seed C before the receiver needs the event. Subsequent fetches
                # go to C and can succeed with the original source unavailable.
                body = source.fetch(message_id, event_size)
                self.assertEqual(sha256(body).hexdigest(), message_id)
                (archive / message_id).write_bytes(body)
                announcements[message_id] = message
                traffic[message_id] = {"notice": len(message), "notice_ciphertext": delivery.encrypted_bytes,
                                       "event": event_size, **reference["event"]}
                return message_id

            def acknowledge(source, receipt, message_id):
                queued = {"recipient": peers["mirror"], "message_id": message_id}
                self.assertIn(queued, source.pending_outgoing())
                self.assertEqual(source.announcement(peers["mirror"], message_id), announcements[message_id])
                mailbox_id = box.send("mirror", "source", receipt)
                delivery, = box.receive("source")
                self.assertEqual((delivery.sender, delivery.mailbox_id, delivery.body),
                                 (peers["mirror"], mailbox_id, receipt))
                ack = source.receive_receipt(delivery.body, authenticated_sender=delivery.sender)
                self.assertEqual(ack["message_id"], message_id)
                self.assertNotIn(queued, source.pending_outgoing())
                box.acknowledge("source", mailbox_id)
                self.assertEqual(tuple(box.receive("source")), ())
                traffic[message_id].update(receipt=len(receipt), receipt_ciphertext=delivery.encrypted_bytes)

            def offline(*_):
                self.fail("a stored application receipt fetched the event again")

            source = inbox("source", "child_transfer")
            receiver = inbox("mirror", "delegated")
            renew_id = deliver(source, receiver, events["child_renew"], restart=True)
            move_id = deliver(source, receiver, events["child_transfer"])
            settle_point = _point(events["child_settle"])
            renew_point = _point(events["child_renew"])
            sender = peers["source"]
            with self.assertRaisesRegex(ValueError, "outside the locally approved view"):
                receiver.apply(sender, renew_id, fetch=offline, spent_outpoint=settle_point)
            receiver = inbox("mirror", "renewed")
            with self.assertRaisesRegex(ValueError, "outside the locally approved view"):
                receiver.apply(sender, move_id, fetch=offline, spent_outpoint=renew_point)
            with self.assertRaises(ValueError):
                receiver.apply(sender, renew_id, fetch=fetch, spent_outpoint=renew_point)
            with self.assertRaises(ValueError):
                receiver.apply(sender, renew_id, fetch=lambda key, size: b"?" + fetch(key, size)[1:],
                               spent_outpoint=settle_point)

            with closing(sqlite3.connect(work / "mirror.sqlite")) as db, db:
                db.execute("""CREATE TRIGGER reject_receipt BEFORE UPDATE OF receipt ON peer_event_deliveries
                              BEGIN SELECT RAISE(ABORT, 'injected receipt write failure'); END""")
            with self.assertRaisesRegex(sqlite3.IntegrityError, "injected receipt write failure"):
                receiver.apply(sender, renew_id, fetch=fetch, spent_outpoint=settle_point)
            self.assertIn({"sender": sender, "message_id": renew_id}, receiver.pending())
            self.assertIsNone(receiver.fetch(renew_id, traffic[renew_id]["event"]))
            with closing(sqlite3.connect(work / "mirror.sqlite")) as db, db:
                db.execute("DROP TRIGGER reject_receipt")

            renew_receipt = receiver.apply(sender, renew_id, fetch=fetch, spent_outpoint=settle_point)
            receiver = inbox("mirror", "renewed")
            self.assertEqual(receiver.apply(sender, renew_id, fetch=offline, spent_outpoint=settle_point), renew_receipt)
            acknowledge(inbox("source", "child_transfer"), renew_receipt, renew_id)
            answers = {"renewed": publish("renewed", 12, "192.0.2.71", "child_renew")}

            receiver = inbox("mirror", "child_transfer")
            move_receipt = receiver.apply(sender, move_id, fetch=fetch, spent_outpoint=renew_point)
            acknowledge(source, move_receipt, move_id)
            answers["child_transfer"] = publish("child_transfer", 13, "192.0.2.72", "child_transfer")
            self.assertEqual(receiver.pending(), [])
            self.assertEqual(source.pending_outgoing(), [])

            active = json.loads((overlay / "provider.json").read_bytes())
            proof = {"chain_config": chain("child_transfer"), "payload": active["payload"], **QUERY}
            authority = direct_verify(wasm, **proof)
            self.assertEqual(authority["status"], "signed")
            self.assertNotIn("lease_spends", authority)
            expected_spends = [
                {"txid": _point(events[name])["txid"], "block_hash": events[name]["block_hash"],
                 "position": events[name]["position"], "spent_outpoint": previous}
                for name, previous in (("child_renew", settle_point), ("child_transfer", renew_point))
            ]
            self.assertNotEqual(expected_spends[0]["block_hash"], expected_spends[1]["block_hash"])
            claims = [(row["txid"], row["block_hash"]) for row in expected_spends]
            claims.extend((_point(events[name])["txid"], events[name]["block_hash"])
                          for name in ("parent_post_update", "child_open", "child_settle"))
            claims.append((expected_spends[1]["txid"], expected_spends[0]["block_hash"]))
            with_spends = direct_verify(wasm, **proof, spend_claims=claims)
            self.assertEqual(with_spends.pop("lease_spends"), expected_spends)
            self.assertEqual(with_spends, authority)

            alternate = [os.getenv(name) for name in ALTERNATE]
            self.assertEqual(bool(alternate[0]), bool(alternate[1]), "provide both alternate approval inputs")
            if all(alternate):
                branch, alternate_events = _approved_export(*alternate)
                event = alternate_events["child_transfer"]
                self.assertEqual(_point(event), _point(events["child_transfer"]))
                self.assertNotEqual(event["block_hash"], events["child_transfer"]["block_hash"])
                alternate_source = inbox("source", "child_transfer", branch)
                alternate_id = deliver(alternate_source, receiver, event)
                self.assertNotEqual(alternate_id, move_id)
                with self.assertRaisesRegex(ValueError, "outside the locally approved view"):
                    receiver.apply(sender, alternate_id, fetch=offline, spent_outpoint=renew_point)
                receiver = inbox("mirror", "child_transfer", branch)
                self.assertEqual(receiver.apply(sender, move_id, fetch=offline, spent_outpoint=renew_point), move_receipt)
                alternate_receipt = receiver.apply(sender, alternate_id, fetch=fetch, spent_outpoint=renew_point)
                self.assertNotEqual(alternate_receipt, move_receipt)
                acknowledge(alternate_source, alternate_receipt, alternate_id)
                self.assertEqual(receiver.pending(), [])

            if report := os.getenv("YNS_PEER_EVENT_REPORT"):
                with Path(report).open("x", encoding="utf-8") as output:
                    json.dump({"events": traffic, "answers": answers, "view_sha256": digest,
                               "alternate_view_sha256": alternate[1]}, output, indent=2)


if __name__ == "__main__":
    unittest.main()
