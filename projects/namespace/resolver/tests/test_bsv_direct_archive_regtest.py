"""Reconcile signed direct-delegation archives through independent local Overlays.

The BSV transactions and views are an approved node export, not a live node.
Each Overlay and signed Zone store has its own process/database and all signing
keys and UTC values here are public regtest fixtures.
"""

import base64
from contextlib import ExitStack
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from test_bsv_direct_online_regtest import _view_prefix
from test_bsv_signed_direct_delegation_regtest import APEX, ENV, QUERY, RUNNER
from test_bsv_signed_overlay_regtest import MIRROR, NEW, OLD, _host, _key, _stop, _submit, view_binding
from test_bsv_signed_overlay_transfer_regtest import _reload

from bsv_archive_notice_inbox import ArchiveNoticeInbox, pack_current_notice
from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES, direct_signed_authority, direct_verify
from bsv_mosaic_yns_client import YnsClient
from bsv_offchain_resolution import sign_records
from bsv_signed_overlay_backend import SignedOverlayBackend
from bsv_signed_overlay_client import loopback_lookup, reconcile
from bsv_signed_zone_discovery import NSCache
from yns_cache import CachePolicy
from yns_offchain_watermark import SnapshotWatermarks
from yns_offchain_wire import compressed_public_key, public_key_hash160, sign_authorization
from yns_online_policy import OnlinePolicy


@unittest.skipUnless(all(os.getenv(name) for name in ENV),
                     "requires approved signed direct node export, verifier and Overlay dependencies")
class DirectArchiveRegtest(unittest.TestCase):
    def _notice(self, stack, work, source, mirror, send, wrong_subject, stale_notice):
        raw = pack_current_notice(source)
        harness = os.getenv("YNS_ARCHIVE_NOTICE_MESSAGEBOX_HARNESS")
        server = os.getenv("YNS_ARCHIVE_NOTICE_MESSAGEBOX_SERVER")
        self.assertEqual(bool(harness), bool(server), "provide both native MessageBox fixtures")
        box = None
        sender, other = (compressed_public_key(_key(index)) for index in (13, 14))
        if harness:
            from messagebox_fixture import local_messagebox

            box = stack.enter_context(local_messagebox(harness, server, work))
            sender, other = box.identities["source"], box.identities["other"]

        inbox = ArchiveNoticeInbox(mirror(), {sender: NEW})
        with self.assertRaisesRegex(ValueError, "unconfigured authenticated"):
            inbox.stage(raw, authenticated_sender=other)
        with self.assertRaisesRegex(ValueError, "locally approved view or Lease"):
            inbox.stage(stale_notice, authenticated_sender=sender)
        self.assertEqual(inbox.pending(), [])

        if box is not None:
            mailbox_id = box.send("source", "mirror", raw)
            delivery, = box.receive("mirror")
            self.assertEqual((delivery.sender, delivery.mailbox_id, delivery.body), (sender, mailbox_id, raw))
            staged = inbox.stage(delivery.body, authenticated_sender=delivery.sender)
            box.restart()
            repeated, = box.receive("mirror")
            self.assertEqual(repeated, delivery)
            self.assertEqual(inbox.stage(repeated.body, authenticated_sender=repeated.sender), staged)
            box.acknowledge("mirror", repeated.mailbox_id)
            self.assertEqual(tuple(box.receive("mirror")), ())
        else:
            staged = inbox.stage(raw, authenticated_sender=sender)
            self.assertEqual(inbox.stage(raw, authenticated_sender=sender), staged)

        inbox = ArchiveNoticeInbox(mirror(), {sender: NEW})
        key = {field: staged[field] for field in ("origin", "notice_id")}
        self.assertEqual(inbox.pending(), [key])
        with self.assertRaisesRegex(ValueError, "authenticated Lease output"):
            inbox.apply(**key, send=wrong_subject)

        def wrong_archive(origin, question):
            reply = deepcopy(send(origin, question))
            reply["outputs"][0]["context"]["archive"] = base64.b64encode(b"{}").decode("ascii")
            return reply

        with self.assertRaises(ValueError):
            inbox.apply(**key, send=wrong_archive)
        self.assertEqual(inbox.pending(), [key])
        self.assertEqual(mirror().run("inventory", {})["status"], "evidence_unavailable")

        def exact_archive(origin, question):
            self.assertEqual(origin, NEW)
            self.assertEqual(question["query"]["operation"], "archive")
            return send(origin, question)

        applied = inbox.apply(**key, send=exact_archive)
        self.assertEqual(applied, {"status": "applied", **key, "reference": source.run("inventory", {})["reference"]})
        self.assertEqual(inbox.pending(), [])
        return {"message_bytes": len(raw), "sender": sender, "receipt": applied,
                "mailbox_encrypted_bytes": delivery.encrypted_bytes if box is not None else None}

    def test_archived_direct_authority_transfer_and_peer_recovery(self):
        directory, digest, checkout, manifest, manifest_digest, _ = map(os.environ.__getitem__, ENV)
        fixture = Path(directory)
        raw_view = (fixture / "view.json").read_bytes()
        self.assertEqual(sha256(raw_view).hexdigest(), digest)
        view = json.loads(raw_view)
        wasm = SimpleNamespace(manifest=Path(manifest), manifest_sha256=manifest_digest)

        def chain(phase):
            return {"profile": DIRECT_PROFILE, "chain": view["genesis"], "rules": DIRECT_RULES,
                    "root_outpoint": view["root_outpoint"], "view": _view_prefix(view, phase)}

        with TemporaryDirectory(prefix="yns-direct-archive-") as directory, ExitStack() as stack:
            work = Path(directory)
            payloads, admissions = {}, {}
            for phase in ("current", "child_transfer"):
                admission = work / f"{phase}.beef"
                result = subprocess.run(
                    [sys.executable, str(RUNNER), "pack", "--phase", phase, "--checkout", checkout,
                     "--evidence", str(fixture / "evidence.json"), "--approved-view", str(fixture / "view.json"),
                     "--view-sha256", digest, "--admission-out", str(admission)],
                    check=True, capture_output=True, timeout=90)
                payloads[phase], admissions[phase] = json.loads(result.stdout), admission.read_bytes().hex()

            old_owner, new_owner, publisher = _key(12), _key(13), _key(14)

            def authority(phase, owner):
                result = direct_verify(wasm, chain(phase) | {"fourthgraph": checkout},
                                       QUERY["name"], QUERY["kind"], payloads[phase])
                self.assertEqual(result["status"], "signed")
                head = direct_signed_authority(result)
                self.assertEqual(head.owner_hash160, public_key_hash160(compressed_public_key(owner)))
                return head

            old = authority("current", old_owner)
            new = authority("child_transfer", new_owner)
            self.assertNotEqual(old.control_outpoint, new.control_outpoint)
            self.assertEqual((old.round_id, old.zone_root), (new.round_id, new.zone_root))

            def signed_archive(head, owner, sequence, value):
                records = [{"key": {"relative": "api", "kind": "A"}, "value": value}]
                authorization = sign_authorization(head.policy_value, head.context, owner)
                snapshot = sign_records(wasm, APEX, head.policy_value, authorization, records,
                                        sequence=sequence, not_before=1001, not_after=1020,
                                        ttl=15, agent_key=publisher)
                return {"authorization": authorization, "snapshot": snapshot, "records": records}

            old_s1 = signed_archive(old, old_owner, 1, "192.0.2.48")
            new_s1 = signed_archive(new, new_owner, 1, "192.0.2.49")
            new_s2 = signed_archive(new, new_owner, 2, "192.0.2.50")

            mirror_store = work / "mirror-store.sqlite"

            def provider(phase, origin):
                return chain(phase) | {"domain": "mo", **QUERY, "payload": payloads[phase],
                    "zone_store": {"fourthgraph": checkout, "manifest": manifest, "manifest_sha256": manifest_digest,
                                   "store": str(mirror_store) if origin == MIRROR else "signed-zone.sqlite",
                                   "time_low": 1004, "time_high": 1004}}

            origins = (OLD, NEW, MIRROR)
            paths = {origin: work / f"provider-{index}" for index, origin in enumerate(origins)}
            real_store = paths[MIRROR] / "signed-zone.sqlite"
            mirror_store.symlink_to(real_store)
            processes, addresses, stores = {}, {}, {}
            for origin in origins:
                config = provider("current", origin)
                processes[origin], addresses[origin] = _host(stack, paths[origin], config)
                stores[origin] = SignedOverlayBackend(config, paths[origin])
                admitted = _submit(addresses[origin], admissions["current"])
                self.assertEqual(admitted["outputsToAdmit"], [0])

            traffic = []

            def send(origin, question):
                reply = loopback_lookup(addresses[origin], question)
                traffic.append({"origin": origin, "operation": question["query"]["operation"],
                                "target": question["query"]["target"],
                                "request_bytes": reply["requestBytes"],
                                "response_bytes": reply["responseBytes"],
                                "decoded_bytes": reply["decodedResponseBytes"]})
                return reply

            self.assertEqual(stores[OLD].run("import", {"archive": old_s1})["status"], "accepted")
            notice_mode = os.getenv("YNS_TEST_ARCHIVE_NOTICE_WASM") == "1"
            stale_notice = pack_current_notice(stores[OLD]) if notice_mode else None
            first = reconcile(stores[MIRROR], send, OLD)
            self.assertEqual((first["status"], first["sequence"]), ("accepted", 1))
            self.assertGreater(first["inventory_bytes"], 0)
            self.assertGreater(first["archive_bytes"], 0)
            duplicate = reconcile(stores[MIRROR], send, OLD)
            self.assertEqual((duplicate["status"], duplicate["archive_bytes"]), ("duplicate", 0))

            def wrong_subject(origin, question):
                reply = deepcopy(send(origin, question))
                self.assertEqual(len(reply["outputs"]), 1)
                reply["outputs"][0]["txid"] = view["root_outpoint"]["txid"]
                return reply

            before_bad = stores[MIRROR].run("inventory", {})
            with self.assertRaises(ValueError):
                reconcile(stores[MIRROR], wrong_subject, OLD)
            self.assertEqual(stores[MIRROR].run("inventory", {}), before_bad)

            for origin in origins:
                config = provider("child_transfer", origin)
                _reload(processes[origin], paths[origin], config, status="view_activated", target=new.target)
                stores[origin] = SignedOverlayBackend(config, paths[origin])
                self.assertEqual(_submit(addresses[origin], admissions["child_transfer"])["outputsToAdmit"], [0])
                self.assertEqual(stores[origin].run("inventory", {})["status"], "evidence_unavailable")

            with self.assertRaises(ValueError):
                stores[NEW].run("import", {"archive": old_s1})
            self.assertEqual(stores[NEW].run("inventory", {})["status"], "evidence_unavailable")
            self.assertEqual(stores[NEW].run("import", {"archive": new_s1})["status"], "accepted")
            self.assertEqual(stores[NEW].run("import", {"archive": new_s2})["status"], "accepted")
            self.assertEqual(stores[MIRROR].run("inventory", {})["status"], "evidence_unavailable")
            mirror_config = provider("child_transfer", MIRROR)
            before = len(traffic)
            notice_sync = None
            if notice_mode:
                def mirror():
                    return SignedOverlayBackend(mirror_config, paths[MIRROR])

                notice_sync = self._notice(stack, work, stores[NEW], mirror, send, wrong_subject, stale_notice)
                recovered = {"status": "accepted", "sequence": notice_sync["receipt"]["reference"]["sequence"],
                             "inventory_bytes": 0, "archive_bytes": traffic[-1]["response_bytes"]}
                recovered_traffic = traffic[-1:]  # The preceding fault probes are separate requests.
            else:
                recovered = reconcile(stores[MIRROR], send, NEW)
                recovered_traffic = traffic[before:]
            self.assertEqual((recovered["status"], recovered["sequence"]), ("accepted", 2))
            if not notice_mode:
                self.assertEqual([row["operation"] for row in recovered_traffic], ["inventory", "archive"])
                self.assertGreater(recovered["inventory_bytes"], 0)
            self.assertGreater(recovered["archive_bytes"], 0)
            repeated = reconcile(stores[MIRROR], send, NEW)
            self.assertEqual((repeated["status"], repeated["archive_bytes"]), ("duplicate", 0))

            latest = stores[MIRROR].run("inventory", {})
            wrong_reference = deepcopy(latest["reference"])
            wrong_reference["object_digest"] = "00" * 32
            with self.assertRaises(ValueError):
                stores[MIRROR].run("import", {"archive": new_s2, "reference": wrong_reference})
            self.assertEqual(stores[MIRROR].run("inventory", {}), latest)

            different_store = deepcopy(mirror_config)
            different_store["zone_store"]["store"] = "other-zone.sqlite"
            other = SignedOverlayBackend(different_store, paths[MIRROR])
            self.assertEqual(other.run("import", {"archive": new_s1})["status"], "accepted")
            _reload(processes[MIRROR], paths[MIRROR], different_store,
                    status="view_rejected", target=new.target)
            inventory_query = {"service": "ls_yns_signed_zone_v1", "query": {
                "domain": APEX, "target": new.target, "height": new.height,
                "operation": "inventory", "authority_profile": DIRECT_PROFILE}}
            inventory_reply = send(MIRROR, inventory_query)
            self.assertEqual(len(inventory_reply["outputs"]), 1)
            selected_output = inventory_reply["outputs"][0]
            self.assertEqual(f'{selected_output["txid"]}:{selected_output["outputIndex"]}', new.control_outpoint)
            self.assertEqual(selected_output["context"], latest)
            still_serving = reconcile(stores[MIRROR], send, NEW)
            self.assertEqual((still_serving["status"], still_serving["archive_bytes"]), ("duplicate", 0))
            self.assertEqual(stores[MIRROR].run("inventory", {}), latest)
            mirror_store.unlink()
            mirror_store.symlink_to(other.store_path)
            try:
                _reload(processes[MIRROR], paths[MIRROR], mirror_config, status="view_rejected", target=new.target)
                self.assertEqual(send(MIRROR, inventory_query)["outputs"][0]["context"], latest)
            finally:
                mirror_store.unlink()
                mirror_store.symlink_to(real_store)
            _reload(processes[MIRROR], paths[MIRROR], mirror_config, status="view_activated", target=new.target)

            expected_sequence = 2
            expected_value = "192.0.2.50"
            if notice_mode:
                # No notification for S3. Independent reconciliation still catches it.
                expected_value = "192.0.2.51"
                new_s3 = signed_archive(new, new_owner, 3, expected_value)
                self.assertEqual(stores[NEW].run("import", {"archive": new_s3})["status"], "accepted")
                missed = reconcile(stores[MIRROR], send, NEW)
                self.assertEqual((missed["status"], missed["sequence"]), ("accepted", 3))
                expected_sequence = 3
                notice_sync["missed_update"] = missed
            _stop(processes[OLD])
            _stop(processes[NEW])
            if notice_mode:
                def offline(*_):
                    self.fail("historical receipt contacted an offline provider")

                inbox = ArchiveNoticeInbox(mirror(), {notice_sync["sender"]: NEW})
                receipt = notice_sync["receipt"]
                self.assertEqual(inbox.apply(NEW, receipt["notice_id"], offline), receipt)
                self.assertEqual(mirror().run("inventory", {})["reference"]["sequence"], 3)
            _stop(processes[MIRROR])
            processes[MIRROR], addresses[MIRROR] = _host(stack, paths[MIRROR], mirror_config, resume=True)
            resumed = SignedOverlayBackend(mirror_config, paths[MIRROR])
            self.assertEqual(resumed.run("inventory", {})["reference"], stores[MIRROR].run("inventory", {})["reference"])
            policy = OnlinePolicy(clock=lambda: 0, utc=lambda: (1004, 1004), max_view_age=300,
                                  max_utc_width=1, clock_slack=0)
            policy.approve(view_binding(chain("child_transfer")))
            client = YnsClient(wasm, send=send, allowed_origins=[MIRROR], ns_cache=NSCache(),
                               watermarks=SnapshotWatermarks(work / "cold.sqlite"),
                               cache_policy=CachePolicy(30, 5, 30), online_policy=policy)
            before = len(traffic)
            answer = client.resolve(QUERY, chain_config=chain("child_transfer") | {"fourthgraph": checkout})
            cold_traffic = traffic[before:]
            self.assertEqual((answer["status"], answer["value"], answer["sequence"], answer["control_outpoint"]),
                             ("record", expected_value, expected_sequence, new.control_outpoint))
            self.assertEqual([row["operation"] for row in cold_traffic], ["route", "record"])
            self.assertTrue(all(row["origin"] == MIRROR and row["target"] == new.target for row in cold_traffic))
            report = {"fixture": "approved BSV regtest archive; fixed UTC, no live node", "view_sha256": digest,
                      "current": {"height": old.height, "target": old.target, "outpoint": old.control_outpoint},
                      "transfer": {"height": new.height, "target": new.target, "outpoint": new.control_outpoint},
                      "initial_sync": first, "recovery": recovered, "duplicate": repeated,
                      "recovery_traffic": recovered_traffic, "cold_answer": answer, "cold_traffic": cold_traffic}
            if notice_mode:
                report["notice_sync"] = notice_sync
            if report_path := os.getenv("YNS_DIRECT_ARCHIVE_REPORT"):
                with Path(report_path).open("x", encoding="utf-8") as output:
                    json.dump(report, output, indent=2)
            print("direct archive receipt:", json.dumps(report, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    unittest.main()
