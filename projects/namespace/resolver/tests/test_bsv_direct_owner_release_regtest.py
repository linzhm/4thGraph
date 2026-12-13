"""Verify two mined generations with the ordinary route and cold evidence CLI."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import yns_namespace
from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES, direct_verify
from bsv_self_verifying_lookup import DIRECT_SCHEMA
from bsv_zone_io import decode, json_bytes, read_bounded, wasm_state
from test_bsv_direct_online_regtest import QUERY, ROOT, RUNNER, _view_prefix
from yns_beef import export_beef_v1
from yns_direct_bundle import MAX_CONTEXT_BYTES, encode_bytes
from yns_direct_fixed_source import DIRECT_FIXED_REVISION
from yns_gossip import ConfirmedEvents


ENV = ("YNS_DIRECT_RELEASE_DIR", "YNS_DIRECT_RELEASE_VIEW_SHA256", "YNS_DIRECT_FOURTHGRAPH",
       "YNS_DIRECT_ZONE_MANIFEST", "YNS_DIRECT_ZONE_MANIFEST_SHA256")
HISTORICAL = ROOT / "fourthgraph" / "namespace" / "bsv_self_verifying_lookup.py"
OLD_VALUE, NEW_VALUE = "192.0.2.45", "192.0.2.46"


@unittest.skipUnless(all(os.getenv(name) for name in ENV), "requires isolated RELEASE and redelivery exports")
class DirectOwnerReleaseRegtest(unittest.TestCase):
    def test_cold_redelivery_rejects_the_released_generation(self):
        directory, view_digest, checkout, manifest, manifest_digest = map(os.environ.__getitem__, ENV)
        fixture = Path(directory)
        view_path = fixture / "view.json"
        raw = read_bounded(view_path, 1024 * 1024)
        self.assertEqual(sha256(raw).hexdigest(), view_digest)
        node_view = decode(raw)
        wasm = SimpleNamespace(manifest=Path(manifest), manifest_sha256=manifest_digest)
        chain = {"profile": DIRECT_PROFILE, "chain": node_view["genesis"], "rules": DIRECT_RULES,
                 "root_outpoint": node_view["root_outpoint"], "fourthgraph": checkout}
        approval_args = ("--checkout", checkout, "--approved-view", view_path, "--view-sha256", view_digest)
        wasm_args = ("--manifest", manifest, "--manifest-sha256", manifest_digest)

        def run(script, *args, cwd=None):
            result = subprocess.run([sys.executable, "-B", str(script), *map(str, args)],
                                    capture_output=True, cwd=cwd, timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
            return json.loads(result.stdout)

        def openings(value):
            records = [{"key": {"relative": "www", "kind": "A"}, "value": value}]
            return {
                field: wasm_state(wasm, "prove_zone_record", records=records, key={"relative": relative, "kind": kind})
                for field, relative, kind in (("proof", "www", "A"), ("policy", "@", "YNSOFFLINE"),
                                              ("cut", "www", "YNSDELEGATION"))
            }

        with TemporaryDirectory(prefix="yns-direct-release-test-") as temp:
            work = Path(temp)
            old, new = openings(OLD_VALUE), openings(NEW_VALUE)

            def pack(phase, proofs, *args):
                proof = work / "record-proof.json"
                proof.write_bytes(json_bytes(proofs["proof"]))
                route = run(RUNNER, "pack", *approval_args, "--evidence", fixture / "evidence.json",
                            "--phase", phase, "--record-proof", proof, *args)
                payload = {"profile": DIRECT_PROFILE, "route": route, "policy": proofs["policy"], "cut": proofs["cut"]}
                self.assertLessEqual(len(json_bytes(payload)), MAX_CONTEXT_BYTES)
                return payload

            def approval(phase):
                return chain | {"view": _view_prefix(node_view, phase)}

            def online(phase, route, name=QUERY["name"]):
                return direct_verify(wasm, approval(phase), name, QUERY["kind"], route)

            def cold(phase, route):
                selected = work / "local-approval.json"
                selected.write_bytes(json_bytes(approval(phase) | {
                    "manifest": manifest, "manifest_sha256": manifest_digest,
                }))
                evidence = work / "record-evidence.json"
                evidence.write_bytes(json_bytes({"schema": DIRECT_SCHEMA, "route": route}))
                with TemporaryDirectory(dir=work, prefix="cold-") as isolated:
                    result = run(HISTORICAL, "--local-approval", selected, "--evidence", evidence,
                                 "--apex", "mo", "--name", QUERY["name"], "--kind", QUERY["kind"],
                                 "--utc-lower", 1004, "--utc-upper", 1004, cwd=isolated)
                    self.assertEqual(list(Path(isolated).iterdir()), [])
                self.assertEqual(result["verification_scope"], "historical")
                self.assertEqual(result["target"], approval(phase)["view"]["target"])
                return result

            original = pack("settlement", old)
            released = pack("released", old)
            redelivered = pack("redelivered", new)
            spent = pack("redelivered", old, "--lease-step", "settle")
            old_at_new = redelivered | {"route": redelivered["route"] | {"proof": old["proof"]}}
            before, after = online("settlement", original), online("redelivered", redelivered)
            for phase, payload, answer, value in (("settlement", original, before, OLD_VALUE),
                                                   ("redelivered", redelivered, after, NEW_VALUE)):
                self.assertEqual((answer["status"], answer["value"]), ("record", value))
                self.assertEqual(answer["lease"]["expiry_height"], answer["height"] + 20)
                result = cold(phase, payload)
                point = answer["lease"]["lease_outpoint"]
                self.assertEqual((result["status"], result["value"], result["control_outpoint"]),
                                 ("record", value, f"{point['txid']}:{point['vout']}"))
            for field in ("lease_outpoint", "round_id", "owner_hash", "zone_root"):
                self.assertNotEqual(before["lease"][field], after["lease"][field])

            view = approval("redelivered")["view"]
            events = decode(read_bounded(fixture / "evidence.json", 4 * 1024 * 1024))["events"]
            with (patch.object(yns_namespace, "FOURTHGRAPH_REVISION", DIRECT_FIXED_REVISION),
                  yns_namespace.approved_session(checkout)):
                feed = ConfirmedEvents(view["checkpoint"], checkout)
                feed.register_branch(view["headers"], view["transaction_counts"], target=view["target"])
                remaining = [feed.ingest(event)["txid"] for name, event in events.items() if name != "release"]
                beef = export_beef_v1(feed, target=view["target"], txids=remaining)
            missing_release = redelivered | {"route": redelivered["route"] | {"beef_b64": encode_bytes(beef)}}

            for phase, payload in (("released", released), ("redelivered", spent), ("redelivered", old_at_new),
                                   ("redelivered", missing_release)):
                with self.subTest(phase=phase, proof=len(payload["route"]["beef_b64"])):
                    result = cold(phase, payload)
                    self.assertEqual(result["status"], "evidence_unavailable")
                    self.assertNotIn("value", result)
            self.assertEqual(online("redelivered", redelivered, name="www.ma")["status"], "evidence_unavailable")

            route = work / "selected-route.json"
            route.write_bytes(json_bytes(redelivered["route"]))
            traced = run(RUNNER, "verify", *approval_args, *wasm_args, "--phase", "redelivered", "--payload", route)
            self.assertEqual([row["operation"] for row in traced["receipts"]],
                             ["open", "bid", "settle", "release", "open", "settle"])
            self.assertEqual(traced["lease"], after["lease"])
