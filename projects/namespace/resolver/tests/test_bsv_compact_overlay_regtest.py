"""Resolve archived regtest deliveries through a local compact Overlay."""

from base64 import b64decode, b64encode
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_bsv_direct_online_regtest import PROFILE, QUERY, RULES, _view_prefix
from test_bsv_signed_overlay_regtest import OLD, _host, _submit, approved_policy, view_binding

from bsv_mosaic_yns_client import YnsClient
from bsv_signed_overlay_client import loopback_lookup
from bsv_signed_zone_discovery import NSCache
from bsv_zone_io import json_bytes
from yns_cache import CachePolicy
from yns_offchain_watermark import SnapshotWatermarks
from yns_online_policy import OnlinePolicyError


ENV = (
    "YNS_COMPACT_MATRIX", "YNS_COMPACT_PROOF_DIR", "YNS_COMPACT_P1_SEAL", "YNS_COMPACT_P8_SEAL",
    "YNS_COMPACT_P1_VIEW_SHA256", "YNS_COMPACT_P8_VIEW_SHA256", "YNS_COMPACT_ORDINARY_PROVIDER",
    "YNS_COMPACT_HOST", "YNS_COMPACT_HOST_SHA256", "YNS_COMPACT_IMAGE_ID",
    "YNS_DIRECT_FOURTHGRAPH", "YNS_DIRECT_ZONE_MANIFEST", "YNS_DIRECT_ZONE_MANIFEST_SHA256",
    "YNS_OVERLAY_PACKAGE_DIR",
)
P32_ENV = ("YNS_COMPACT_P32_SEAL", "YNS_COMPACT_P32_VIEW_SHA256")
EXPECTED = {
    1: ("f08234c2f732012f241673cdf3892b03aa4f23cfaacefffd4c53995881417e8a", 112, 1837, 3049),
    8: ("802e3dc5d30700e27a46089833c62d0b7003eb94c82ed16f4db779bee00292ca", 118, 2129, 4441),
    32: ("b1b892d52593132ea946c107b64b1c0e082fc9f466a007c765833594d09ebd07", 142, 2130, 10009),
}


@unittest.skipUnless(all(os.getenv(name) for name in ENV),
                     "requires approved matrix views, real compact receipts and pinned local Overlay tools")
class CompactOverlayRegtest(unittest.TestCase):
    def _fixture(self, participants, checkout):
        matrix = Path(os.environ["YNS_COMPACT_MATRIX"]) / str(participants)
        proof = Path(os.environ["YNS_COMPACT_PROOF_DIR"])
        trial = proof / f"p{participants}"
        raw_view = (matrix / "view.json").read_bytes()
        self.assertEqual(sha256(raw_view).hexdigest(), os.environ[f"YNS_COMPACT_P{participants}_VIEW_SHA256"])
        document = json.loads(raw_view)
        view = _view_prefix(document, "settlement")
        chain = {"profile": PROFILE, "chain": document["genesis"], "rules": RULES,
                 "root_outpoint": document["root_outpoint"], "view": view, "fourthgraph": checkout}

        raw = {"receipt": Path(os.environ[f"YNS_COMPACT_P{participants}_SEAL"]).read_bytes(),
               "journal": (trial / "expected.journal").read_bytes(),
               "anchors": (trial / "anchors.json").read_bytes(),
               "opening": (proof / "zone-opening.json").read_bytes(), "coverage": b""}
        txid, height, peer_bytes, view_bytes = EXPECTED[participants]
        self.assertEqual((json.loads(raw["anchors"])["settle"]["txid"], view["height"]), (txid, height))
        self.assertEqual((len(raw["receipt"]), len(raw["journal"])), (256, 584))
        self.assertEqual(sum(map(len, raw.values())), peer_bytes)
        self.assertEqual(len(raw_view), view_bytes)
        sidecar = {"schema": "yns.direct-compact-lease/1", "target": view["target"], "height": height,
                   "receipt": b64encode(raw["receipt"]).decode("ascii"),
                   "journal": b64encode(raw["journal"]).decode("ascii"),
                   "anchors": json.loads(raw["anchors"]), "opening": json.loads(raw["opening"]), "coverage": []}
        return chain, sidecar

    def test_real_receipts_cold_cache_refresh_and_selected_view(self):
        from bsv_direct_compact import CompactProvenance

        checkout = os.environ["YNS_DIRECT_FOURTHGRAPH"]
        wasm = SimpleNamespace(manifest=Path(os.environ["YNS_DIRECT_ZONE_MANIFEST"]),
                               manifest_sha256=os.environ["YNS_DIRECT_ZONE_MANIFEST_SHA256"])
        provenance = CompactProvenance(Path(os.environ["YNS_COMPACT_HOST"]),
                                       os.environ["YNS_COMPACT_HOST_SHA256"], os.environ["YNS_COMPACT_IMAGE_ID"])
        ordinary = json.loads(Path(os.environ["YNS_COMPACT_ORDINARY_PROVIDER"]).read_bytes())
        p32_inputs = [bool(os.getenv(name)) for name in P32_ENV]
        self.assertEqual(any(p32_inputs), all(p32_inputs), "configure both 32-participant fixture inputs")
        participants_cases = (1, 8, 32) if all(p32_inputs) else (1, 8)
        fixtures = {n: self._fixture(n, checkout) for n in participants_cases}

        with TemporaryDirectory(prefix="yns-compact-overlay-") as directory, ExitStack() as stack:
            work = Path(directory)
            traffic, report = [], {}

            def provider(label, chain=None, sidecar=None):
                if sidecar is None:
                    _, endpoint = _host(stack, work / label, ordinary)
                else:
                    evidence = work / f"{label}.json"
                    evidence.write_bytes(json_bytes(sidecar))
                    # Static compact fixture with the selected namespace identity.
                    config = {**ordinary, "root_outpoint": chain["root_outpoint"]}
                    with patch.dict(os.environ, YNS_OVERLAY_COMPACT_EVIDENCE=str(evidence)):
                        _, endpoint = _host(stack, work / label, config)
                return endpoint

            def resolver(label, endpoint, policy, *, compact=True, after_reply=None):
                def send(origin, question):
                    self.assertEqual(origin, OLD)
                    reply = loopback_lookup(endpoint, question, http_gzip=False)
                    traffic.append((question, reply))
                    if after_reply is not None:
                        after_reply()
                    return reply

                options = {"compact_provenance": provenance} if compact else {}
                return YnsClient(wasm, send=send, allowed_origins=[OLD], ns_cache=NSCache(),
                                 watermarks=SnapshotWatermarks(work / f"{label}.sqlite"),
                                 cache_policy=CachePolicy(30, 5, 30), online_policy=policy, **options)

            def check_answer(answer, chain, participants):
                txid, height, _, _ = EXPECTED[participants]
                self.assertEqual(answer["status"], "record", answer)
                self.assertEqual((answer["name"], answer["kind"], answer["value"]),
                                 ("www.mo", "A", "192.0.2.45"))
                self.assertEqual((answer["control_outpoint"], answer["height"], answer["target"]),
                                 (f"{txid}:0", height, chain["view"]["target"]))

            for participants, (chain, sidecar) in fixtures.items():
                with self.subTest(participants=participants):
                    label = f"p{participants}"
                    endpoint = provider(label, chain, sidecar)
                    client = resolver(label, endpoint, approved_policy(chain))
                    before = len(traffic)
                    cold = client.resolve(QUERY, chain_config=chain)
                    check_answer(cold, chain, participants)
                    self.assertEqual(len(traffic) - before, 1)
                    self.assertEqual(cold["ns_source"], "configured")
                    self.assertGreater(cold["ttl"], 0)
                    question, reply = traffic[-1]
                    self.assertEqual(question["service"], "ls_yns_compact_lease_v1")
                    self.assertEqual(question["query"]["target"], chain["view"]["target"])
                    self.assertEqual(reply["compactProof"], sidecar)
                    self.assertEqual(reply["contentEncoding"], "identity")
                    expected_response = len(json_bytes({"type": "freeform", "result": sidecar}))
                    self.assertEqual((reply["requestBytes"], reply["responseBytes"], reply["decodedResponseBytes"]),
                                     (len(json_bytes(question)), expected_response, expected_response))
                    report[label] = {name: reply[name] for name in
                                     ("requestBytes", "responseBytes", "decodedResponseBytes")}
                    view_bytes = EXPECTED[participants][3]
                    lookup_bytes = reply["requestBytes"] + reply["responseBytes"]
                    report[label].update(lookupBodyBytes=lookup_bytes, approvedViewFixtureBytes=view_bytes,
                                         lookupAndApprovedViewFixtureBytes=lookup_bytes + view_bytes)

                    warm = client.resolve(QUERY, chain_config=chain)
                    check_answer(warm, chain, participants)
                    self.assertEqual((warm["ns_source"], warm["sources"]), ("cache", []))
                    self.assertEqual(len(traffic) - before, 1)
                    refreshed = client.resolve({**QUERY, "refresh": True}, chain_config=chain)
                    check_answer(refreshed, chain, participants)
                    self.assertEqual(len(traffic) - before, 2)

            p8_chain, p8_sidecar = fixtures[8]
            stale = {**fixtures[1][1], "target": p8_sidecar["target"], "height": p8_sidecar["height"]}
            stale_client = resolver("stale", provider("stale", p8_chain, stale), approved_policy(p8_chain))
            before = len(traffic)
            stale_reply = stale_client.resolve(QUERY, chain_config=p8_chain)
            self.assertEqual(traffic[before][1]["compactProof"], stale)
            self.assertEqual(stale_reply["status"], "evidence_unavailable")
            self.assertNotIn("value", stale_reply)
            self.assertNotIn("control_outpoint", stale_reply)

            settled_view = p8_chain["view"]
            previous_target = bytes.fromhex(settled_view["headers"][-1])[4:36][::-1].hex()
            previous_view = {**settled_view, "height": settled_view["height"] - 1,
                             "target": previous_target, "headers": settled_view["headers"][:-1],
                             "transaction_counts": {block: count for block, count in
                                                    settled_view["transaction_counts"].items()
                                                    if block != settled_view["target"]}}
            self.assertEqual(previous_view["height"], 117)
            self.assertIn(previous_target, previous_view["transaction_counts"])
            previous_chain = {**p8_chain, "view": previous_view}
            # Keep the true P8 evidence and namespace. Change only the request
            # locator to the authenticated parent of its SETTLE block.
            premature = {**p8_sidecar, "target": previous_target, "height": previous_view["height"]}
            early = resolver("before-settlement", provider("before-settlement", previous_chain, premature),
                             approved_policy(previous_chain))
            before = len(traffic)
            result = early.resolve(QUERY, chain_config=previous_chain)
            self.assertEqual(len(traffic) - before, 1)
            question, reply = traffic[-1]
            self.assertEqual(question["query"]["root_outpoint"], p8_chain["root_outpoint"])
            self.assertEqual(reply["compactProof"], premature)
            self.assertEqual((result["status"], result["target"], result["height"]),
                             ("evidence_unavailable", previous_target, 117))
            self.assertNotIn("value", result)
            self.assertNotIn("control_outpoint", result)

            policy = approved_policy(p8_chain)
            replaced = False

            def replace_approval():
                nonlocal replaced
                if not replaced:
                    policy.approve(view_binding(p8_chain))
                    replaced = True

            race = resolver("approval-race", provider("approval-race", p8_chain, p8_sidecar), policy,
                            after_reply=replace_approval)
            before = len(traffic)
            with self.assertRaises(OnlinePolicyError):
                race.resolve(QUERY, chain_config=p8_chain)
            check_answer(race.resolve(QUERY, chain_config=p8_chain), p8_chain, 8)
            self.assertEqual(len(traffic) - before, 2)

            endpoint = provider("ordinary")
            route = ordinary["payload"]["route"]
            _submit(endpoint, b64decode(route["beef_b64"], validate=True).hex())
            ordinary_chain = {field: ordinary[field] for field in
                              ("profile", "chain", "rules", "root_outpoint", "view")}
            ordinary_chain["fourthgraph"] = checkout
            normal = resolver("normal", endpoint, approved_policy(ordinary_chain), compact=False)
            result = normal.resolve(QUERY, chain_config=ordinary_chain)
            point = route["lease_outpoint"]
            self.assertEqual((result["status"], result["value"], result["control_outpoint"]),
                             ("record", "192.0.2.22", f"{point['txid']}:{point['vout']}"))

            if report_path := os.getenv("YNS_COMPACT_OVERLAY_REPORT"):
                with Path(report_path).open("x", encoding="utf-8") as output:
                    json.dump(report, output, indent=2)
                    output.write("\n")
