"""Resolve a direct-pay Lease after mined owner transitions and renewal."""

import base64
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from test_bsv_direct_online_regtest import QUERY, RUNNER, _view_prefix
from test_bsv_signed_overlay_regtest import OLD, _host, _submit, approved_policy, view_binding
from test_bsv_signed_overlay_transfer_regtest import _reload
from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES, direct_verify
from bsv_mosaic_yns_client import YnsClient
from bsv_signed_overlay_client import loopback_lookup
from bsv_signed_zone_discovery import NSCache
from bsv_zone_io import json_bytes, wasm_state
from yns_cache import CachePolicy
from yns_direct_bundle import MAX_CONTEXT_BYTES
from yns_offchain_watermark import SnapshotWatermarks

ENV = ("YNS_DIRECT_LIFECYCLE_DIR", "YNS_DIRECT_LIFECYCLE_VIEW_SHA256", "YNS_DIRECT_FOURTHGRAPH",
       "YNS_DIRECT_ZONE_MANIFEST", "YNS_DIRECT_ZONE_MANIFEST_SHA256", "YNS_OVERLAY_PACKAGE_DIR")
OLD_VALUE = "192.0.2.45"
NEW_VALUE = "192.0.2.46"


@unittest.skipUnless(all(os.getenv(name) for name in ENV),
                     "requires node lifecycle export, approved view and Zone WASM, and pinned Overlay package")
class DirectLeaseLifecycleRegtest(unittest.TestCase):
    def test_cold_resolution_follows_the_renewed_outpoint(self):
        directory, view_digest, checkout, manifest, manifest_digest, _ = map(os.environ.__getitem__, ENV)
        fixture = Path(directory)
        view_path = fixture / "view.json"
        view_raw = view_path.read_bytes()
        self.assertEqual(sha256(view_raw).hexdigest(), view_digest)
        node_view = json.loads(view_raw)
        wasm = SimpleNamespace(manifest=Path(manifest), manifest_sha256=manifest_digest)
        approval_args = ("--checkout", checkout, "--approved-view", view_path, "--view-sha256", view_digest)
        zone_args = ("--manifest", manifest, "--manifest-sha256", manifest_digest)

        def run(command, *args):
            result = subprocess.run([sys.executable, str(RUNNER), command, *map(str, args)],
                                    capture_output=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
            return json.loads(result.stdout)

        def openings(value):
            records = [{"key": {"relative": "www", "kind": "A"}, "value": value}]
            return {
                name: wasm_state(wasm, "prove_zone_record", records=records, key={"relative": relative, "kind": kind})
                for name, relative, kind in (("record", "www", "A"), ("policy", "@", "YNSOFFLINE"),
                                             ("cut", "www", "YNSDELEGATION"))
            }

        def config(view):
            return {"profile": DIRECT_PROFILE, "chain": node_view["genesis"], "rules": DIRECT_RULES,
                    "root_outpoint": node_view["root_outpoint"], "view": view}

        with TemporaryDirectory(prefix="yns-direct-lease-lifecycle-") as directory, ExitStack() as stack:
            work = Path(directory)
            old, new = openings(OLD_VALUE), openings(NEW_VALUE)
            old_proof, new_proof = work / "old-proof.json", work / "new-proof.json"
            old_proof.write_bytes(json_bytes(old["record"]))
            new_proof.write_bytes(json_bytes(new["record"]))

            def pack(phase, proof, openings, *args):
                route = run("pack", *approval_args, "--phase", phase, "--evidence", fixture / "evidence.json",
                            "--record-proof", proof, *args)
                payload = {"profile": DIRECT_PROFILE, "route": route, "policy": openings["policy"],
                           "cut": openings["cut"]}
                self.assertLessEqual(len(json_bytes(payload)), MAX_CONTEXT_BYTES)
                return payload

            delivery, live, expired = (config(_view_prefix(node_view, phase))
                                       for phase in ("settlement", "renewed", "expiry"))
            delivery_chain, live_chain, expired_chain = (route | {"fourthgraph": checkout}
                                                          for route in (delivery, live, expired))
            initial = pack("settlement", old_proof, old)
            current = pack("renewed", new_proof, new)
            stale = pack("renewed", old_proof, old, "--lease-step", "settle")
            late = pack("expiry", new_proof, new)
            self.assertEqual(initial["route"]["lease_outpoint"], stale["route"]["lease_outpoint"])
            self.assertNotEqual(stale["route"]["lease_outpoint"], current["route"]["lease_outpoint"])
            self.assertEqual(late["route"]["lease_outpoint"], current["route"]["lease_outpoint"])

            for label, payload, expected in (("stale", stale, "spent"), ("live", current, "current")):
                path = work / f"{label}.json"
                path.write_bytes(json_bytes(payload["route"]))
                result = run("verify", *approval_args, *zone_args, "--phase", "renewed", "--payload", path)
                self.assertEqual((result["status"], result["target"]), (expected, live["view"]["target"]))
                self.assertEqual(result["lease"]["lease_outpoint"], payload["route"]["lease_outpoint"])
                self.assertEqual([entry["operation"] for entry in result["receipts"]],
                                 ["open", "bid", "settle"] + ([] if label == "stale" else
                                                              ["update", "transfer", "renew"]))
                if label == "stale":
                    old_lease = result["lease"]
                else:
                    renewed = result["lease"]

            self.assertEqual(old_lease["expiry_height"], delivery["view"]["height"] + 20)
            self.assertEqual(renewed["round_id"], old_lease["round_id"])
            self.assertNotEqual(renewed["owner_hash"], old_lease["owner_hash"])
            self.assertNotEqual(renewed["zone_root"], old_lease["zone_root"])
            self.assertEqual(renewed["expiry_height"], old_lease["expiry_height"] + 10)
            self.assertEqual(expired["view"]["height"], renewed["expiry_height"])

            def check_payload(chain, payload, expected):
                answer = direct_verify(wasm, chain, QUERY["name"], QUERY["kind"], payload)
                self.assertEqual((answer["status"], answer["target"], answer["height"]),
                                 (expected, chain["view"]["target"], chain["view"]["height"]))
                return answer

            delivered = check_payload(delivery_chain, initial, "record")
            self.assertEqual(delivered["value"], OLD_VALUE)
            self.assertEqual(delivered["lease"], old_lease)
            check_payload(live_chain, stale, "evidence_unavailable")
            old_opening = current | {"route": current["route"] | {"proof": old["record"]}}
            check_payload(live_chain, old_opening, "evidence_unavailable")

            # Derive a prefix of the approved branch at the original expiry.
            old_expiry = old_lease["expiry_height"]
            self.assertGreater(old_expiry, live["view"]["height"])
            header = bytes.fromhex(node_view["headers"][old_expiry - node_view["checkpoint"]["height"] - 1])
            mid_tip = {"height": old_expiry, "target": sha256(sha256(header).digest()).digest()[::-1].hex()}
            scoped_view = node_view | {"views": node_view["views"] | {"original_expiry": mid_tip}}
            mid_chain = config(_view_prefix(scoped_view, "original_expiry")) | {"fourthgraph": checkout}
            remaining = old_expiry - live["view"]["height"] + 1
            mid = late | {"route": late["route"] | {"target": mid_tip["target"],
                                                   "blocks": late["route"]["blocks"][:remaining]}}
            active = check_payload(mid_chain, mid, "record")
            self.assertEqual(active["value"], NEW_VALUE)
            self.assertEqual(active["lease"], renewed)

            provider = work / "provider"
            process, endpoint = _host(stack, provider, live | {"domain": "mo", **QUERY, "payload": current})
            admitted = _submit(endpoint, base64.b64decode(current["route"]["beef_b64"], validate=True).hex())
            point = current["route"]["lease_outpoint"]
            self.assertEqual(admitted["outputsToAdmit"], [point["vout"]])
            traffic = []

            def send(origin, question):
                self.assertEqual(origin, OLD)
                reply = loopback_lookup(endpoint, question)
                traffic.append({key: reply[key] for key in ("requestBytes", "responseBytes",
                                                            "decodedResponseBytes", "contentEncoding")})
                return reply

            policy = approved_policy(live_chain)
            client = YnsClient(wasm, send=send, allowed_origins=[OLD], ns_cache=NSCache(),
                               watermarks=SnapshotWatermarks(work / "watermarks.sqlite"),
                               cache_policy=CachePolicy(30, 5, 30), online_policy=policy)
            live_ticket, _ = policy.begin(view_binding(live_chain))
            cold = client.resolve(QUERY, chain_config=live_chain, _expected_ticket=live_ticket)
            self.assertEqual((cold["status"], cold["value"], cold["target"]),
                             ("record", NEW_VALUE, live["view"]["target"]))
            self.assertEqual(cold["control_outpoint"], f"{point['txid']}:{point['vout']}")
            self.assertEqual(len(traffic), 1)
            self.assertEqual(traffic[0]["contentEncoding"], "gzip")
            self.assertLess(traffic[0]["responseBytes"], traffic[0]["decodedResponseBytes"])
            warm = client.resolve(QUERY, chain_config=live_chain, _expected_ticket=live_ticket)
            self.assertEqual((warm["status"], warm["value"], warm["ns_source"]), ("record", NEW_VALUE, "cache"))
            self.assertEqual(len(traffic), 1)

            policy.approve(view_binding(expired_chain))
            expired_ticket, _ = policy.begin(view_binding(expired_chain))
            _reload(process, provider, expired | {"domain": "mo", **QUERY, "payload": late},
                    status="view_activated", target=expired["view"]["target"])
            final = client.resolve(QUERY, chain_config=expired_chain, _expected_ticket=expired_ticket)
            self.assertEqual((final["status"], final["height"], final["target"], final["control_outpoint"]),
                             ("expired", renewed["expiry_height"], expired["view"]["target"],
                              cold["control_outpoint"]))
            self.assertNotIn("value", final)
            self.assertEqual(len(traffic), 2)

            if report := os.getenv("YNS_DIRECT_LIFECYCLE_REPORT"):
                with Path(report).open("x", encoding="utf-8") as output:
                    json.dump({"renewed": renewed, "original_expiry": mid_tip, "views": node_view["views"],
                               "cold": traffic[0], "warm_requests": 0, "expired": traffic[1],
                               "status": {"delivery": delivered["status"], "old_control": "spent",
                                          "old_zone": "evidence_unavailable",
                                          "original_expiry": active["status"], "renewed_expiry": final["status"]}},
                              output, indent=2)


if __name__ == "__main__":
    unittest.main()
