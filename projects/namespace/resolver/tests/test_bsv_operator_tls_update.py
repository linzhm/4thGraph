"""Replay a mined www.mo UPDATE through three local Overlay processes and HTTPS."""

import base64
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from messagebox_fixture import local_messagebox
from research.prepare_operator_www_fixture import NEW_VALUE, OLD_VALUE, QUERY, prepare_fixture
from test_bsv_direct_overlay_recovery_regtest import DRIVER, _applied_anchor, _wait_event
from test_bsv_peer_event_regtest import MAILBOX, _archive_fetcher
from test_bsv_signed_overlay_regtest import MIRROR, NEW, OLD, _host, _stop, _submit, view_binding

from bsv_direct_lookup import DIRECT_PROFILE
from bsv_mosaic_yns_client import YnsClient
from bsv_peer_chain_event import DirectChainEventVerifier
from bsv_signed_overlay_client import _question, loopback_lookup, operator_overlay_lookup
from bsv_signed_zone_discovery import NSCache
from bsv_zone_io import WasmSession, json_bytes, save_atomic
from yns_cache import CachePolicy
from yns_offchain_watermark import SnapshotWatermarks
from yns_online_policy import OnlinePolicy


ENV = ("YNS_OPERATOR_WWW_FIXTURE", "YNS_OPERATOR_WWW_VIEW_SHA256", "YNS_OPERATOR_WWW_EVIDENCE_SHA256",
       "YNS_DIRECT_FOURTHGRAPH",
       "YNS_DIRECT_ZONE_MANIFEST", "YNS_DIRECT_ZONE_MANIFEST_SHA256", "YNS_OVERLAY_PACKAGE_DIR")
ORIGINS = (OLD, NEW, MIRROR)
BODY_LIMIT = 4 * 1024 * 1024


def _local_tls(directory):
    """Generate one gateway CA and a short-lived server certificate."""
    now = datetime.now(timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    server_key = ec.generate_private_key(ec.SECP256R1())
    authority = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"YNS fixture CA {directory.name}")])
    localhost = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])

    def builder(subject, key):
        return (x509.CertificateBuilder().subject_name(subject).issuer_name(authority)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1)))

    ca = (builder(authority, ca_key).add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .sign(ca_key, hashes.SHA256()))
    leaf = (builder(localhost, server_key).add_extension(x509.BasicConstraints(ca=False, path_length=None),
                                                       critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    ca_file, cert_file, key_file = (directory / name for name in ("ca.pem", "server.pem", "server-key.pem"))
    ca_file.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    cert_file.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(server_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                   serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_file, key_file)
    return context, ca_file


def _gateway(stack, context, overlay):
    """Forward lookup only, with the option to replay the captured HTTP entity unchanged."""
    upstream = urlsplit(overlay)
    state = SimpleNamespace(mode="forward", captured=None, last=None)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            if self.path != "/lookup":
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 64 * 1024:
                self.send_error(413)
                return
            request = self.rfile.read(length)
            if state.mode == "offline":
                status, headers, entity = 503, {}, b""
            elif state.mode == "replay":
                status, headers, entity = state.captured
            else:
                connection = HTTPConnection(upstream.hostname, upstream.port, timeout=10)
                try:
                    forwarded = {key: self.headers[key] for key in
                                 ("Content-Type", "X-Aggregation", "Accept-Encoding") if key in self.headers}
                    connection.request("POST", "/lookup", body=request, headers=forwarded)
                    reply = connection.getresponse()
                    status = reply.status
                    headers = {key: reply.headers[key] for key in ("Content-Type", "Content-Encoding")
                               if key in reply.headers}
                    entity = reply.read(BODY_LIMIT + 1)
                finally:
                    connection.close()
                if len(entity) > BODY_LIMIT:
                    self.send_error(502)
                    return
                if status == 200:
                    state.captured = (status, headers, entity)

            state.last = {"http_status": status, "request_bytes": len(request), "response_bytes": len(entity),
                          "response_body_sha256": sha256(entity).hexdigest()}
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(entity)))
            self.end_headers()
            self.wfile.write(entity)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler, bind_and_activate=False)
    stack.callback(server.server_close)
    server.server_bind()
    server.server_activate()
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()

    def stop():
        server.shutdown()
        thread.join()

    stack.callback(stop)
    state.endpoint = f"https://localhost:{server.server_address[1]}"
    return state


def _point(outpoint):
    return f"{outpoint['txid']}:{outpoint['vout']}"


@unittest.skipUnless(all(os.getenv(name) for name in ENV),
                     "requires approved www.mo UPDATE fixtures, pinned Zone WASM and Overlay package")
class OperatorTlsUpdateTest(unittest.TestCase):
    def test_real_update_rejects_exact_old_https_body_and_recovers(self):
        directory, view_digest, evidence_digest, checkout, manifest, manifest_digest, _ = (
            map(os.environ.__getitem__, ENV))
        fixture = Path(directory)
        wasm = SimpleNamespace(manifest=Path(manifest), manifest_sha256=manifest_digest)
        self.assertEqual(sha256(wasm.manifest.read_bytes()).hexdigest(), manifest_digest)

        with TemporaryDirectory(prefix="yns-www-mo-https-") as directory, ExitStack() as stack:
            work = Path(directory)
            configs, chains, leases, update, events = prepare_fixture(
                fixture, wasm, checkout, view_digest, evidence_digest,
            )
            points = {branch: _point(lease["lease_outpoint"]) for branch, lease in leases.items()}
            recipient = work / "primary"
            approval, stage, sources = (work / name for name in ("approved-view.json", "stage.json", "sources.json"))
            save_atomic(approval, json_bytes(chains["old"]["view"]))
            recovery_env = {"YNS_OVERLAY_RECOVERY_STAGE": str(stage), "YNS_OVERLAY_RECOVERY_VIEW": str(approval)}
            processes, gateways, addresses, destinations = {}, {}, {}, {}
            for origin, label, config in zip(ORIGINS, ("primary", "replay", "mirror"),
                                              (configs["old"], configs["old"], configs["new"])):
                with patch.dict(os.environ, recovery_env if origin == OLD else {}):
                    processes[origin], endpoint = _host(stack, work / label, config)
                addresses[origin] = endpoint
                if origin == OLD:
                    observed = _applied_anchor(recipient / "overlay.sqlite", points["old"])
                    expected = (1, config["view"]["height"], config["view"]["target"])
                    if observed != expected:
                        stdout = (recipient / "host.stdout").read_text(errors="replace")[-4000:]
                        stderr = (recipient / "host.stderr").read_text(errors="replace")[-4000:]
                        self.assertEqual(observed, expected, msg=f"Managed Overlay startup\n{stdout}\n{stderr}")
                else:
                    route = config["payload"]["route"]
                    admitted = _submit(endpoint, base64.b64decode(route["beef_b64"], validate=True).hex())
                    self.assertEqual(admitted["outputsToAdmit"], [route["lease_outpoint"]["vout"]])
                context, ca_file = _local_tls(work / label)
                gateway = gateways[origin] = _gateway(stack, context, endpoint)
                destinations[origin] = {"endpoint": gateway.endpoint, "tls_ca": str(ca_file.relative_to(work))}
            transport = operator_overlay_lookup(destinations, directory=work)
            attempts, samples = [], {}

            def send(origin, question):
                gateway = gateways[origin]
                gateway.last = None
                started = perf_counter()
                try:
                    reply = transport(origin, question)
                finally:
                    self.assertIsNotNone(gateway.last)
                    attempts.append({"origin": origin, **gateway.last,
                                     "query_target": question["query"]["target"],
                                     "lookup_elapsed_ms": round((perf_counter() - started) * 1000, 3)})
                row = attempts[-1]
                self.assertEqual(reply["requestBytes"], row["request_bytes"])
                self.assertEqual(reply["responseBytes"], row["response_bytes"])
                self.assertEqual(reply["responseBodySha256"], row["response_body_sha256"])
                row.update(transport_elapsed_ms=reply["elapsedMs"], encoding=reply["contentEncoding"],
                           decoded_response_bytes=reply["decodedResponseBytes"], outputs=len(reply["outputs"]))
                return reply

            def resolver(label, origins):
                clock = SimpleNamespace(seconds=0)
                policy = OnlinePolicy(clock=lambda: clock.seconds,
                                      utc=lambda: (1000 + clock.seconds, 1000 + clock.seconds),
                                      max_view_age=1800, max_utc_width=1, clock_slack=0)
                policy.approve(view_binding(chains["old"]))
                client = YnsClient(wasm, send=send, allowed_origins=origins, ns_cache=NSCache(),
                                   watermarks=SnapshotWatermarks(work / f"{label}.sqlite"),
                                   cache_policy=CachePolicy(600, 5, 600), online_policy=policy)
                return client, policy, clock

            def resolve(stage, client, branch, *, refresh=False):
                offset = len(attempts)
                started = perf_counter()
                answer = client.resolve(QUERY | {"refresh": refresh}, chain_config=chains[branch])
                rows = attempts[offset:]
                samples[stage] = {"answer": answer, "attempts": rows,
                                  "elapsed_ms": round((perf_counter() - started) * 1000, 3),
                                  "request_bytes": sum(row["request_bytes"] for row in rows),
                                  "response_bytes": sum(row["response_bytes"] for row in rows)}
                self.assertEqual(answer["target"], chains[branch]["view"]["target"])
                return answer, rows

            def assert_record(answer, branch, ttl):
                self.assertEqual((answer["status"], answer["value"], answer["control_outpoint"], answer["ttl"]),
                                 ("record", OLD_VALUE if branch == "old" else NEW_VALUE, points[branch], ttl))

            def assert_unavailable(answer):
                self.assertEqual((answer["status"], answer["ttl"]), ("evidence_unavailable", 0))
                self.assertNotIn("value", answer)
                self.assertNotIn("control_outpoint", answer)

            # Authenticate the old response through the SDK before replaying its exact entity.
            replay_reader, _, _ = resolver("capture", [NEW])
            old_answer, old_rows = resolve("capture_authentic_old", replay_reader, "old")
            assert_record(old_answer, "old", 600)
            self.assertEqual(len(old_rows), 1)
            self.assertEqual(old_rows[0]["outputs"], 1)
            old_entity = gateways[NEW].captured
            self.assertIsNotNone(old_entity)
            self.assertTrue(old_entity[2])
            gateways[NEW].mode = "replay"

            ttl_reader, _, ttl_clock = resolver("ttl", [OLD])
            assert_record(resolve("ttl_prime", ttl_reader, "old")[0], "old", 600)
            gateways[OLD].mode = "offline"
            ttl_clock.seconds = 599
            hit, rows = resolve("ttl_599", ttl_reader, "old")
            assert_record(hit, "old", 1)
            self.assertEqual((hit["ns_source"], rows), ("cache", []))
            for seconds in (600, 601):
                ttl_clock.seconds = seconds
                outcome, rows = resolve(f"ttl_{seconds}", ttl_reader, "old")
                assert_unavailable(outcome)
                self.assertEqual([(row["origin"], row["http_status"]) for row in rows], [(OLD, 503)])
            gateways[OLD].mode = "forward"

            reader, policy, clock = resolver("failover", ORIGINS)
            assert_record(resolve("warm_old", reader, "old")[0], "old", 600)
            clock.seconds = 599
            hit, rows = resolve("warm_before_view_change", reader, "old")
            assert_record(hit, "old", 1)
            self.assertEqual((hit["ns_source"], rows), ("cache", []))
            old_view = chains["old"]["view"]
            new_view = chains["new"]["view"]
            old_question = _question("mo", old_view["target"], old_view["height"], "route",
                                     authority_profile=DIRECT_PROFILE, **QUERY)
            swapped_ca = {**destinations[OLD], "tls_ca": destinations[NEW]["tls_ca"]}
            wrong_trust = operator_overlay_lookup({OLD: swapped_ca}, directory=work)
            gateways[OLD].last = None
            with self.assertRaises(ValueError):
                wrong_trust(OLD, old_question)
            self.assertIsNone(gateways[OLD].last)
            self.assertEqual(len(send(OLD, old_question)["outputs"]), 1)
            save_atomic(approval, json_bytes(new_view))
            self.assertEqual(send(OLD, old_question)["outputs"], [])
            policy.approve(view_binding(chains["new"]))

            gateways[MIRROR].mode = "offline"
            no_proof, rows = resolve("new_view_without_current_proof", reader, "new")
            assert_unavailable(no_proof)
            self.assertEqual([(row["origin"], row["status"]) for row in no_proof["sources"]],
                             [(origin, "unavailable") for origin in ORIGINS])
            self.assertEqual([(row["origin"], row["http_status"]) for row in rows],
                             [(OLD, 200), (NEW, 200), (MIRROR, 503)])
            self.assertEqual(rows[1]["response_body_sha256"], old_rows[0]["response_body_sha256"])

            gateways[MIRROR].mode = "forward"
            current, rows = resolve("new_view_fallback", reader, "new")
            assert_record(current, "new", 600)
            self.assertEqual([(row["origin"], row["status"]) for row in current["sources"]],
                             [(OLD, "unavailable"), (NEW, "unavailable"), (MIRROR, "verified")])
            self.assertEqual([row["origin"] for row in rows], list(ORIGINS))
            self.assertEqual([row["outputs"] for row in rows], [0, 1, 1])
            self.assertEqual(rows[1]["response_body_sha256"], old_rows[0]["response_body_sha256"])
            self.assertEqual(rows[1]["response_bytes"], len(old_entity[2]))
            self.assertEqual((rows[1]["encoding"], old_rows[0]["encoding"]), ("gzip", "gzip"))
            self.assertNotEqual(rows[1]["query_target"], old_rows[0]["query_target"])

            gateways[MIRROR].mode = "offline"
            no_proof, rows = resolve("new_view_refresh_without_current_proof", reader, "new", refresh=True)
            assert_unavailable(no_proof)
            self.assertEqual([(row["origin"], row["status"]) for row in no_proof["sources"]],
                             [(origin, "unavailable") for origin in ORIGINS])
            self.assertEqual([(row["origin"], row["http_status"]) for row in rows],
                             [(OLD, 200), (NEW, 200), (MIRROR, 503)])
            self.assertEqual(rows[1]["response_body_sha256"], old_rows[0]["response_body_sha256"])
            self.assertEqual(gateways[NEW].captured, old_entity)

            # A only observed a local approval change. Its recovery driver
            # polls B and C, while B keeps replaying the authenticated old body.
            save_atomic(sources, json_bytes({origin: destinations[origin] for origin in (NEW, MIRROR)}))
            provider = recipient / "provider.json"
            database = recipient / "overlay.sqlite"
            baseline = provider.read_bytes()
            driver_log, driver_error = work / "recovery.stdout", work / "recovery.stderr"
            driver = subprocess.Popen([sys.executable, str(DRIVER), str(provider), str(stage),
                                       str(approval), str(sources), "--interval", "0.5"],
                                      stdout=stack.enter_context(driver_log.open("wb")),
                                      stderr=stack.enter_context(driver_error.open("wb")))
            stack.callback(_stop, driver)
            target = new_view["target"]
            unavailable = _wait_event(driver, driver_log, driver_error,
                                      status="evidence_unavailable", target=target)
            self.assertEqual([(row["origin"], row["operation"]) for row in unavailable["attempts"]],
                             [(NEW, "route"), (MIRROR, "route")])
            self.assertEqual(gateways[NEW].last["response_body_sha256"], old_rows[0]["response_body_sha256"])
            self.assertFalse(stage.exists())
            self.assertEqual(provider.read_bytes(), baseline)

            host_log, host_error = recipient / "host.stdout", recipient / "host.stderr"
            new_payload = configs["new"]["payload"]
            wrong_record = new_payload["route"] | {"proof": configs["old"]["payload"]["route"]["proof"]}
            wrong_zone = configs["new"] | {"payload": new_payload | {"route": wrong_record}}
            offset = host_log.stat().st_size
            save_atomic(stage, json_bytes({"baseline_sha256": sha256(baseline).hexdigest(), "config": wrong_zone}))
            _wait_event(processes[OLD], host_log, host_error, status="view_rejected",
                        target=old_view["target"], offset=offset)
            self.assertEqual(provider.read_bytes(), baseline)
            self.assertIsNone(_applied_anchor(database, points["new"]))

            offset = host_log.stat().st_size
            started = perf_counter()
            gateways[MIRROR].mode = "forward"
            prepared = _wait_event(driver, driver_log, driver_error, status="staged", target=target)
            self.assertEqual(prepared["route"]["origin"], MIRROR)
            self.assertGreater(prepared["route"]["response_bytes"], 0)
            self.assertEqual(prepared["outpoint"], leases["new"]["lease_outpoint"])
            self.assertEqual([(row["origin"], row["operation"]) for row in prepared["attempts"]], [(NEW, "route")])
            self.assertNotIn("archive", prepared)
            _wait_event(processes[OLD], host_log, host_error, status="view_activated", target=target, offset=offset)
            activation_ms = round((perf_counter() - started) * 1000, 3)
            committed = provider.read_bytes()
            anchor = (1, update["height"], update["block_hash"])
            self.assertEqual(json.loads(committed), configs["new"])
            self.assertEqual(_applied_anchor(database, points["new"]), anchor)
            _wait_event(driver, driver_log, driver_error, status="already_active", target=target)
            _stop(driver)
            gateways[MIRROR].mode = "offline"
            _stop(processes[MIRROR])

            def assert_cold(label):
                cold, cold_policy, _ = resolver(label, [OLD])
                cold_policy.approve(view_binding(chains["new"]))
                answer, rows = resolve(label, cold, "new")
                assert_record(answer, "new", 600)
                self.assertEqual([row["origin"] for row in rows], [OLD])
                self.assertEqual(send(OLD, old_question)["outputs"], [])

            assert_cold("cold_after_mirror_shutdown")
            _stop(processes[OLD])
            restart_log, restart_error = recipient / "restart.stdout", recipient / "restart.stderr"
            port = str(urlsplit(addresses[OLD]).port)
            restarted = subprocess.Popen(
                ["node", str(DRIVER.parent / "overlay/host.mjs"), sys.executable, str(provider), str(database), port],
                env=dict(os.environ, **recovery_env), stdout=stack.enter_context(restart_log.open("wb")),
                stderr=stack.enter_context(restart_error.open("wb")),
            )
            stack.callback(_stop, restarted)
            ready = _wait_event(restarted, restart_log, restart_error, status="ready", target=None)
            self.assertEqual(ready["port"], int(port))
            self.assertEqual(provider.read_bytes(), committed)
            self.assertEqual(_applied_anchor(database, points["new"]), anchor)
            assert_cold("cold_after_recipient_restart")

            late_notice = {}
            if all(os.getenv(name) for name in MAILBOX):
                offset = restart_log.stat().st_size
                retained_stage = stage.read_bytes() if stage.exists() else None
                late_notice = {"late_notice": self._assert_late_first_notice(
                    work, stack, chains["new"], events, wasm, provider, stage, approval)}
                self.assertEqual(provider.read_bytes(), committed)
                self.assertEqual(stage.read_bytes() if stage.exists() else None, retained_stage)
                self.assertEqual(_applied_anchor(database, points["new"]), anchor)
                assert_cold("cold_after_late_notice")
                self.assertNotIn(b'"status":"view_activated"', restart_log.read_bytes()[offset:])

            if report := os.getenv("YNS_OPERATOR_WWW_TLS_REPORT"):
                with Path(report).open("x", encoding="utf-8") as stream:
                    json.dump({"scope": "three local official Overlay processes behind fixture HTTPS gateways",
                               "byte_scope": "HTTP request and encoded response entities, excluding headers and TLS",
                               "pinned_node_view_sha256": view_digest, "wasm_manifest_sha256": manifest_digest,
                               "pinned_node_evidence_sha256": evidence_digest,
                               "leases": leases, "update_confirmation": update, "samples": samples,
                               "managed_recovery": {"before_mirror_available": unavailable, "staged": prepared,
                                                    "mirror_available_to_activation_ms": activation_ms},
                               **late_notice}, stream,
                              indent=2)
                    stream.write("\n")

    def _assert_late_first_notice(self, work, stack, chain, events, wasm, provider, stage, approval):
        from bsv_peer_btp import decode_frame, open_peer_message
        from bsv_peer_event_inbox import PeerEventInbox, direct_peer_scope
        from bsv_overlay_peer_recovery import PeerOverlayRecovery

        box = stack.enter_context(local_messagebox(*map(os.environ.__getitem__, MAILBOX), work))
        sender, receiver = (box.identities[role] for role in ("source", "mirror"))
        scope = direct_peer_scope(chain, "mo")
        db = work / "late-incoming.sqlite"

        def inbox(path, identity, peer):
            return PeerEventInbox(path, wasm, scope=scope, identity=identity, peers=[peer],
                                  verifier=DirectChainEventVerifier(chain))

        source = inbox(work / "late-outgoing.sqlite", sender, receiver)
        destination = inbox(db, receiver, sender)

        def unexpected_route(*_):
            self.fail("a late notice requested a route for the already active view")

        worker = PeerOverlayRecovery(provider, stage, approval, db, wasm, identity=receiver, peers=[sender],
                                     checkout=chain["fourthgraph"], send=unexpected_route, origins=[MIRROR])
        references = {}
        with WasmSession(wasm.manifest, wasm.manifest_sha256) as session:
            for action in ("settle", "update"):
                notice = source.queue(events[action], receiver)
                ref = decode_frame(open_peer_message(session, notice), "event-ref")["body"]
                references[action] = ref
                mailbox_id = box.send("source", "mirror", notice)
                delivery, = box.receive("mirror")
                self.assertEqual((delivery.sender, delivery.mailbox_id, delivery.body), (sender, mailbox_id, notice))
                staged = worker.receive(delivery.body, authenticated_sender=delivery.sender,
                                        acknowledge=lambda: box.acknowledge("mirror", mailbox_id))
                self.assertEqual(staged["message_id"], ref["message_id"])
                self.assertIsNone(destination.application_receipt(sender, ref["message_id"]))

        archive = work / "late-event-archive"
        retrieve = _archive_fetcher(stack, archive)
        updated = references["update"]
        expected_fetch = (updated["message_id"], updated["payload_bytes"])
        (archive / expected_fetch[0]).write_bytes(source.fetch(*expected_fetch))
        fetched = []

        def fetch(peer, digest, size):
            self.assertEqual((peer, digest, size), (sender, *expected_fetch))
            body = retrieve(digest, size)
            fetched.append((digest, len(body)))
            return body

        def reply(peer, raw):
            self.assertEqual(peer, sender)
            box.send("mirror", "source", raw)

        result = worker.run(fetch=fetch, reply=reply, poll_routes=False)
        self.assertEqual({row["message_id"]: row["status"] for row in result["notifications"]},
                         {references["settle"]["message_id"]: "pending", updated["message_id"]: "admitted"})
        self.assertIsNone(result["recovery"])
        self.assertEqual(fetched, [expected_fetch])
        self.assertIsNone(destination.application_receipt(sender, references["settle"]["message_id"]))
        receipt, = box.receive("source")
        self.assertEqual((receipt.sender, receipt.body),
                         (receiver, destination.application_receipt(sender, updated["message_id"])))
        self.assertEqual(source.receive_receipt(receipt.body, authenticated_sender=receipt.sender)["message_id"],
                         updated["message_id"])
        box.acknowledge("source", receipt.mailbox_id)
        self.assertEqual(source.pending_outgoing(), [{"recipient": receiver,
                                                      "message_id": references["settle"]["message_id"]}])
        return {"notifications": result["notifications"], "event_fetch_bytes": [size for _, size in fetched],
                "receipt_ciphertext_bytes": receipt.encrypted_bytes}

    @unittest.skipUnless(all(os.getenv(name) for name in MAILBOX), "requires pinned native MessageBox binaries")
    def test_native_notice_recovers_ordinary_route_without_polling(self):
        from bsv_peer_btp import decode_frame, open_peer_message
        from bsv_peer_event_inbox import PeerEventInbox, direct_peer_scope
        from bsv_overlay_peer_recovery import PeerOverlayRecovery

        fixture, view_digest, evidence_digest, checkout, manifest, manifest_digest, _ = map(os.environ.__getitem__, ENV)
        wasm = SimpleNamespace(manifest=Path(manifest), manifest_sha256=manifest_digest)
        with TemporaryDirectory(prefix="yns-www-mo-notice-") as directory, ExitStack() as stack:
            work = Path(directory)
            configs, chains, leases, update, events = prepare_fixture(
                Path(fixture), wasm, checkout, view_digest, evidence_digest,
            )
            old_view, new_view = (chains[branch]["view"] for branch in ("old", "new"))
            recipient = work / "recipient"
            approval, stage = work / "approval.json", work / "stage.json"
            provider = recipient / "provider.json"
            db = work / "incoming.sqlite"
            save_atomic(approval, json_bytes(old_view))
            with patch.dict(os.environ, {"YNS_OVERLAY_RECOVERY_STAGE": str(stage),
                                         "YNS_OVERLAY_RECOVERY_VIEW": str(approval)}):
                host, host_address = _host(stack, recipient, configs["old"])
            mirror, mirror_address = _host(stack, work / "mirror", configs["new"])
            lease_beef = configs["new"]["payload"]["route"]["beef_b64"]
            self.assertEqual(_submit(mirror_address, base64.b64decode(lease_beef, validate=True).hex())["outputsToAdmit"],
                             [leases["new"]["lease_outpoint"]["vout"]])
            context, ca_file = _local_tls(work / "mirror")
            gateway = _gateway(stack, context, mirror_address)
            transport = operator_overlay_lookup({MIRROR: {"endpoint": gateway.endpoint, "tls_ca": str(ca_file)}},
                                                directory=work)
            route_traffic, event_traffic = [], []

            def send(origin, question):
                reply = transport(origin, question)
                route_traffic.append({"origin": origin, "operation": question["query"]["operation"],
                                      "request_bytes": reply["requestBytes"], "response_bytes": reply["responseBytes"]})
                return reply

            archive = work / "third-party-event-archive"
            retrieve = _archive_fetcher(stack, archive)
            box = stack.enter_context(local_messagebox(*map(os.environ.__getitem__, MAILBOX), work))
            sender, receiver = (box.identities[role] for role in ("source", "mirror"))

            def inbox(path, branch, identity, peer):
                chain = chains[branch]
                return PeerEventInbox(path, wasm, scope=direct_peer_scope(chain, "mo"), identity=identity,
                                      peers=[peer], verifier=DirectChainEventVerifier(chain))

            def receiver_worker():
                return PeerOverlayRecovery(provider, stage, approval, db, wasm, identity=receiver, peers=[sender],
                                           checkout=checkout, send=send, origins=[MIRROR])

            source = inbox(work / "outgoing.sqlite", "new", sender, receiver)
            announcement = source.queue(events["update"], receiver)
            with WasmSession(wasm.manifest, wasm.manifest_sha256) as session:
                reference = decode_frame(open_peer_message(session, announcement), "event-ref")["body"]
            message_id, frame_size = reference["message_id"], reference["payload_bytes"]
            event_bytes = source.fetch(message_id, frame_size)
            self.assertEqual(sha256(event_bytes).hexdigest(), message_id)
            (archive / message_id).write_bytes(event_bytes)

            def fetch(peer, digest, size):
                self.assertEqual((peer, digest, size), (sender, message_id, frame_size))
                raw = retrieve(digest, size)
                event_traffic.append(len(raw))
                return raw

            worker = receiver_worker()
            mailbox_id = box.send("source", "mirror", announcement)
            delivery, = box.receive("mirror")
            self.assertEqual((delivery.sender, delivery.mailbox_id, delivery.body), (sender, mailbox_id, announcement))
            pending_notice = {"sender": sender, "message_id": message_id}

            def acknowledge_initial():
                self.assertEqual(inbox(db, "old", receiver, sender).pending(), [pending_notice])
                box.acknowledge("mirror", mailbox_id)

            staged = worker.receive(delivery.body, authenticated_sender=delivery.sender, acknowledge=acknowledge_initial)
            self.assertEqual(staged, pending_notice | {"status": "staged"})
            box.restart()
            self.assertEqual(box.receive("mirror"), ())

            def unexpected_receipt(*_):
                self.fail("an unapproved observation produced an application receipt")

            worker = receiver_worker()
            before = worker.run(fetch=fetch, reply=unexpected_receipt, poll_routes=False)
            self.assertEqual(before["notifications"], [pending_notice | {"status": "pending"}])
            self.assertIsNone(before["recovery"])
            self.assertEqual((event_traffic, route_traffic), ([], []))
            self.assertFalse(stage.exists())

            old_question = _question("mo", old_view["target"], old_view["height"], "route",
                                     authority_profile=DIRECT_PROFILE, **QUERY)
            self.assertEqual(len(loopback_lookup(host_address, old_question)["outputs"]), 1)
            host_log, host_error = recipient / "host.stdout", recipient / "host.stderr"
            offset = host_log.stat().st_size
            started = perf_counter()
            save_atomic(approval, json_bytes(new_view))
            self.assertEqual(loopback_lookup(host_address, old_question)["outputs"], [])
            lost_receipts = []

            def lose_receipt(peer, raw):
                self.assertEqual(peer, sender)
                lost_receipts.append(raw)

            # The embedded receiver has its own approved pins. Only the
            # separately launched Overlay host needs the CLI environment.
            with patch.dict(os.environ):
                for variable in ("YNS_DIRECT_FOURTHGRAPH", "YNS_DIRECT_ZONE_MANIFEST", "YNS_DIRECT_ZONE_MANIFEST_SHA256"):
                    os.environ.pop(variable)
                accepted = worker.run(fetch=fetch, reply=lose_receipt, poll_routes=False)
            self.assertEqual(accepted["notifications"], [pending_notice | {"status": "admitted"}])
            self.assertEqual((accepted["recovery"]["status"], accepted["recovery"]["route"]["origin"]),
                             ("staged", MIRROR))
            self.assertEqual(accepted["recovery"]["outpoint"], leases["new"]["lease_outpoint"])
            self.assertEqual(event_traffic, [frame_size])
            self.assertEqual([(row["origin"], row["operation"]) for row in route_traffic], [(MIRROR, "route")])
            target = new_view["target"]
            _wait_event(host, host_log, host_error, status="view_activated", target=target, offset=offset)
            activation_ms = round((perf_counter() - started) * 1000, 3)
            self.assertEqual(json.loads(provider.read_bytes()), configs["new"])
            outpoint = _point(leases["new"]["lease_outpoint"])
            self.assertEqual(_applied_anchor(recipient / "overlay.sqlite", outpoint),
                             (1, update["height"], update["block_hash"]))
            outgoing = {"recipient": receiver, "message_id": message_id}
            self.assertEqual(source.pending_outgoing(), [outgoing])
            lost_receipt, = lost_receipts
            self.assertEqual(box.receive("source"), ())

            gateway.mode = "offline"
            _stop(mirror)
            box.restart()
            worker = receiver_worker()
            self.assertEqual(source.announcement(receiver, message_id), announcement)
            retry_id = box.send("source", "mirror", announcement)
            retry, = box.receive("mirror")
            self.assertEqual((retry.sender, retry.mailbox_id, retry.body), (sender, retry_id, announcement))
            worker.receive(retry.body, authenticated_sender=retry.sender,
                           acknowledge=lambda: box.acknowledge("mirror", retry_id))

            def return_receipt(peer, raw):
                self.assertEqual(peer, sender)
                self.assertEqual(raw, lost_receipt)
                box.send("mirror", "source", raw)

            history = worker.run(fetch=fetch, reply=return_receipt, poll_routes=False)
            self.assertEqual(history["notifications"], [pending_notice | {"status": "historical"}])
            self.assertIsNone(history["recovery"])
            self.assertEqual(event_traffic, [frame_size])
            self.assertEqual(len(route_traffic), 1)
            receipt, = box.receive("source")
            self.assertEqual((receipt.sender, receipt.body), (receiver, lost_receipt))
            self.assertEqual(source.receive_receipt(receipt.body, authenticated_sender=receipt.sender)["message_id"],
                             message_id)
            box.acknowledge("source", receipt.mailbox_id)
            self.assertEqual(source.pending_outgoing(), [])

            policy = OnlinePolicy(clock=lambda: 0, utc=lambda: (1000, 1000), max_view_age=1800,
                                  max_utc_width=0, clock_slack=0)
            policy.approve(view_binding(chains["new"]))
            client = YnsClient(wasm, send=lambda _, question: loopback_lookup(host_address, question),
                               allowed_origins=[OLD], ns_cache=NSCache(),
                               watermarks=SnapshotWatermarks(work / "cold.sqlite"),
                               cache_policy=CachePolicy(600, 5, 600), online_policy=policy)
            answer = client.resolve(QUERY, chain_config=chains["new"])
            self.assertEqual((answer["status"], answer["value"], answer["target"], answer["control_outpoint"]),
                             ("record", NEW_VALUE, target, outpoint))

            if report := os.getenv("YNS_OPERATOR_WWW_PEER_REPORT"):
                with Path(report).open("x", encoding="utf-8") as stream:
                    json.dump({"scope": "local native MessageBox, retained regtest and loopback Overlay",
                               "pinned_node_view_sha256": view_digest, "pinned_node_evidence_sha256": evidence_digest,
                               "before_approval": before, "accepted": accepted, "historical_retry": history,
                               "approval_to_activation_ms": activation_ms, "answer": answer,
                               "notice_bytes": len(announcement), "notice_ciphertext_bytes": delivery.encrypted_bytes,
                               "retry_ciphertext_bytes": retry.encrypted_bytes, "receipt_bytes": len(receipt.body),
                               "receipt_ciphertext_bytes": receipt.encrypted_bytes,
                               "event_fetch_bytes": event_traffic, "https_route_bodies": route_traffic}, stream, indent=2)
                    stream.write("\n")
