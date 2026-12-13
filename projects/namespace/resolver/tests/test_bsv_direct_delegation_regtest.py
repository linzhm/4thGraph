"""Resolve an ordinary direct-pay child and its parent on one real BSV view."""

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
from test_bsv_signed_overlay_regtest import MIRROR, OLD, _host, _stop, _submit, approved_policy, view_binding
from test_bsv_signed_overlay_transfer_regtest import _reload
from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES, direct_verify
from bsv_mosaic_yns_client import YnsClient
from bsv_signed_overlay_client import loopback_lookup
from bsv_signed_zone_discovery import NSCache
from bsv_zone_io import json_bytes, wasm_state
from yns_cache import CachePolicy
from yns_direct_bundle import MAX_DELEGATION_CONTEXT_BYTES
from yns_offchain_watermark import SnapshotWatermarks

RUNNER = Path(__file__).resolve().parents[1] / "research/replay_direct_delegation.py"
ENV = ("YNS_DIRECT_DELEGATION_DIR", "YNS_DIRECT_DELEGATION_VIEW_SHA256", "YNS_DIRECT_FOURTHGRAPH",
       "YNS_DIRECT_ZONE_MANIFEST", "YNS_DIRECT_ZONE_MANIFEST_SHA256", "YNS_OVERLAY_PACKAGE_DIR")
QUERY = {"name": "api.pay.mo", "kind": "A"}
PHASES = ("delegated", "renewed", "current", "expiry")
ADDRESS = "192.0.2.47"


def _outpoint(point):
    return f"{point['txid']}:{point['vout']}"


@unittest.skipUnless(all(os.getenv(name) for name in ENV),
                     "requires node delegation export, approved view and Zone WASM, and pinned Overlay package")
class DirectDelegationRegtest(unittest.TestCase):
    def test_parent_and_child_follow_the_approved_view_and_effective_expiry(self):
        directory, digest, checkout, manifest, manifest_digest, _ = map(os.environ.__getitem__, ENV)
        fixture = Path(directory)
        evidence_path, view_path = fixture / "evidence.json", fixture / "view.json"
        raw_view = view_path.read_bytes()
        self.assertEqual(sha256(raw_view).hexdigest(), digest)
        view, evidence = json.loads(raw_view), json.loads(evidence_path.read_bytes())
        self.assertEqual(view["views"]["settlement"]["height"], 112)
        wasm = SimpleNamespace(manifest=Path(manifest), manifest_sha256=manifest_digest)

        def pack(phase, admission):
            result = subprocess.run(
                [sys.executable, str(RUNNER), "pack", "--phase", phase, "--checkout", checkout,
                 "--evidence", str(evidence_path), "--approved-view", str(view_path), "--view-sha256", digest,
                 "--admission-out", str(admission)],
                capture_output=True, timeout=90,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
            payload = json.loads(result.stdout)
            self.assertLessEqual(len(json_bytes(payload)), MAX_DELEGATION_CONTEXT_BYTES)
            return payload

        def config(phase):
            return {"profile": DIRECT_PROFILE, "chain": view["genesis"], "rules": DIRECT_RULES,
                    "root_outpoint": view["root_outpoint"], "view": _view_prefix(view, phase)}

        def verify(phase, payload, expected):
            chain = config(phase) | {"fourthgraph": checkout}
            result = direct_verify(wasm, chain, QUERY["name"], QUERY["kind"], payload)
            self.assertEqual((result["status"], result["target"], result["height"]),
                             (expected, chain["view"]["target"], chain["view"]["height"]))
            return result

        with TemporaryDirectory(prefix="yns-direct-delegation-") as directory, ExitStack() as stack:
            work = Path(directory)
            admissions = {phase: work / f"admit-{phase}.beef" for phase in PHASES}
            proofs = {phase: pack(phase, admissions[phase]) for phase in PHASES}
            routes = {phase: payload["delegation"] for phase, payload in proofs.items()}
            at_delegation = verify("delegated", proofs["delegated"], "record")
            at_renewal = verify("renewed", proofs["renewed"], "record")
            at_update = verify("current", proofs["current"], "record")
            at_expiry = verify("expiry", proofs["expiry"], "expired")
            for result in (at_delegation, at_renewal, at_update):
                self.assertEqual(result["value"], ADDRESS)
            for role in ("parent_lease", "lease"):
                self.assertEqual(at_delegation[role]["round_id"], at_renewal[role]["round_id"])
                self.assertEqual(at_renewal[role]["round_id"], at_update[role]["round_id"])
                self.assertNotEqual(at_delegation[role]["lease_outpoint"], at_renewal[role]["lease_outpoint"])
                self.assertEqual(at_update[role], at_expiry[role])
            self.assertNotEqual(at_delegation["parent_lease"]["owner_hash"], at_renewal["parent_lease"]["owner_hash"])
            self.assertNotEqual(at_renewal["parent_lease"]["zone_root"], at_update["parent_lease"]["zone_root"])
            self.assertEqual(at_renewal["parent_lease"]["owner_hash"], at_update["parent_lease"]["owner_hash"])
            self.assertEqual(at_renewal["lease"], at_update["lease"])
            self.assertEqual(at_delegation["lease"]["expiry_height"] + 10, at_renewal["lease"]["expiry_height"])
            self.assertGreater(at_expiry["lease"]["expiry_height"], at_expiry["height"])
            self.assertEqual(at_expiry["effective_expiry_height"], at_expiry["height"])
            self.assertEqual(at_expiry["parent_lease"]["expiry_height"], at_expiry["height"])

            renewed, current = routes["renewed"], routes["current"]
            old_cut = wasm_state(wasm, "prove_zone_record", records=evidence["zones"]["parent_initial"],
                                 key={"relative": "pay", "kind": "YNSDELEGATION"})
            stale_parent = renewed | {"parent": routes["delegated"]["parent"],
                                      "blocks": routes["delegated"]["blocks"] + renewed["blocks"]}
            bad_blocks = deepcopy(renewed["blocks"])
            first_ref = next(index for index, entry in enumerate(bad_blocks[0]["transactions"])
                             if isinstance(entry, dict))
            stale_child = at_delegation["lease"]["lease_outpoint"]["txid"]
            self.assertNotEqual(bad_blocks[0]["transactions"][first_ref]["txid_ref"], stale_child)
            bad_blocks[0]["transactions"][first_ref] = {"txid_ref": stale_child}
            self.assertEqual(current["cut_at_open"]["value"], current["zone"]["cut"]["value"])
            self.assertNotEqual(current["cut_at_open"], current["zone"]["cut"])
            negatives = {
                "old_parent": ("renewed", stale_parent),
                "wrong_cut_at_open": ("renewed", renewed | {"cut_at_open": old_cut}),
                "wrong_current_cut": ("renewed", renewed | {"zone": renewed["zone"] | {"cut": old_cut}}),
                "later_cut_proof_at_open": ("current", current | {"cut_at_open": current["zone"]["cut"]}),
                "wrong_target": ("renewed", renewed | {"target": routes["delegated"]["target"]}),
                "wrong_block_reference": ("renewed", renewed | {"blocks": bad_blocks}),
            }
            for label, (phase, delegation) in negatives.items():
                with self.subTest(rejected=label):
                    denied = verify(phase, {"profile": DIRECT_PROFILE, "delegation": delegation},
                                    "evidence_unavailable")
                    self.assertNotIn("value", denied)

            def provider(phase):
                return config(phase) | {"domain": "mo", **QUERY, "payload": proofs[phase]}

            provider_dir = work / "provider"
            process, endpoint = _host(stack, provider_dir, provider("delegated"))
            samples, traffic = {}, []

            def send(origin, question):
                self.assertEqual(origin, OLD)
                reply = loopback_lookup(endpoint, question)
                traffic.append({"query": question["query"], **{key: reply[key] for key in (
                    "requestBytes", "responseBytes", "decodedResponseBytes", "contentEncoding",
                )}})
                return reply

            policy = approved_policy(config("delegated"))
            client = YnsClient(wasm, send=send, allowed_origins=[OLD], ns_cache=NSCache(),
                               watermarks=SnapshotWatermarks(work / "watermarks.sqlite"),
                               cache_policy=CachePolicy(30, 5, 30), online_policy=policy)
            for phase, expected, height in (("delegated", "record", 122), ("renewed", "record", 124),
                                            ("current", "record", 125), ("expiry", "expired", 132)):
                chain = config(phase) | {"fourthgraph": checkout}
                if phase != "delegated":
                    policy.approve(view_binding(chain))
                    _reload(process, provider_dir, provider(phase), status="view_activated",
                            target=chain["view"]["target"])
                point = routes[phase]["child"]["lease_outpoint"]
                if phase in {"delegated", "renewed"}:
                    admitted = _submit(endpoint, admissions[phase].read_bytes().hex())
                    self.assertEqual(admitted["outputsToAdmit"], [point["vout"]])
                ticket, _ = policy.begin(view_binding(chain))
                count = len(traffic)
                answer = client.resolve(QUERY, chain_config=chain, _expected_ticket=ticket)
                self.assertEqual((answer["status"], answer["height"], answer["target"], answer["control_outpoint"]),
                                 (expected, height, chain["view"]["target"], _outpoint(point)))
                self.assertEqual(len(traffic), count + 1)
                sent = traffic[-1]
                self.assertEqual((sent["query"]["target"], sent["query"]["height"]),
                                 (chain["view"]["target"], height))
                self.assertEqual(sent["contentEncoding"], "gzip")
                self.assertLess(sent["responseBytes"], sent["decodedResponseBytes"])
                samples[phase] = {key: value for key, value in sent.items() if key != "query"} | {"status": expected}
                if expected == "record":
                    self.assertEqual(answer["value"], ADDRESS)
                    warm = client.resolve(QUERY, chain_config=chain, _expected_ticket=ticket)
                    self.assertEqual((warm["value"], warm["ns_source"]), (ADDRESS, "cache"))
                    self.assertEqual(len(traffic), count + 1)
                    samples[phase]["warm_requests"] = len(traffic) - count - 1
                else:
                    self.assertNotIn("value", answer)

            _stop(process)
            self.assertIsNotNone(process.poll())
            mirror, mirror_endpoint = _host(stack, work / "mirror", provider("current"))
            point = routes["current"]["child"]["lease_outpoint"]
            admitted = _submit(mirror_endpoint, admissions["current"].read_bytes().hex())
            self.assertEqual(admitted["outputsToAdmit"], [point["vout"]])
            captured = []

            def send_mirror(origin, question):
                self.assertEqual(origin, MIRROR)
                reply = loopback_lookup(mirror_endpoint, question)
                captured.append(reply)
                return reply

            mirror_chain = config("current") | {"fourthgraph": checkout}
            mirror_policy = approved_policy(mirror_chain)
            mirror_client = YnsClient(wasm, send=send_mirror, allowed_origins=[MIRROR], ns_cache=NSCache(),
                                      watermarks=SnapshotWatermarks(work / "mirror-watermarks.sqlite"),
                                      cache_policy=CachePolicy(30, 5, 30), online_policy=mirror_policy)
            ticket, _ = mirror_policy.begin(view_binding(mirror_chain))
            mirrored = mirror_client.resolve(QUERY, chain_config=mirror_chain, _expected_ticket=ticket)
            self.assertEqual((mirrored["status"], mirrored["value"], mirrored["height"],
                              mirrored["target"], mirrored["control_outpoint"]),
                             ("record", ADDRESS, 125, at_update["target"], _outpoint(point)))
            self.assertEqual(len(captured), 1)
            mirror_reply = captured[0]
            self.assertEqual(len(mirror_reply["outputs"]), 1)
            _stop(mirror)
            self.assertIsNotNone(mirror.poll())
            offline = verify("current", mirror_reply["outputs"][0]["context"], "record")
            self.assertEqual(offline, at_update)

            if report := os.getenv("YNS_DIRECT_DELEGATION_REPORT"):
                with Path(report).open("x", encoding="utf-8") as output:
                    json.dump({"http": samples, "views": view["views"], "approved_view_bytes": len(raw_view),
                               "context_bytes": {phase: len(json_bytes(payload)) for phase, payload in proofs.items()},
                               "shared_beef_bytes": {phase: len(base64.b64decode(route["beef_b64"], validate=True))
                                                     for phase, route in routes.items()},
                               "delegated": at_delegation, "renewed": at_renewal, "current": at_update,
                               "expiry": at_expiry, "rejected": list(negatives),
                               "mirror_after_primary_closed": {
                                   key: mirror_reply[key] for key in ("requestBytes", "responseBytes",
                                                                      "decodedResponseBytes", "contentEncoding")
                               },
                               "offline_after_providers_closed": {"verified": True, "status": offline["status"],
                                                                  "value": offline["value"]}}, output, indent=2)


if __name__ == "__main__":
    unittest.main()
