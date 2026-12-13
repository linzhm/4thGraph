"""Exercise the independent client against an explicitly approved node export."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "research/replay_direct_fixed_zone.py"
ENV = ("YNS_DIRECT_EVIDENCE_DIR", "YNS_DIRECT_VIEW_SHA256", "YNS_DIRECT_FOURTHGRAPH",
       "YNS_DIRECT_ZONE_MANIFEST", "YNS_DIRECT_ZONE_MANIFEST_SHA256")
sys.path[:0] = [str(ROOT / "fourthgraph/namespace"), str(ROOT / "python")]
import yns_namespace
from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES, _open_lease_record, direct_verify
from bsv_zone_io import wasm_state
from yns_direct_bundle import MAX_CONTEXT_BYTES, compact_coverage, expand_coverage


class DirectOnlineGuardsTests(unittest.TestCase):
    def test_opening_stops_at_the_signed_policy_or_child_cut(self):
        for replies, status, kinds in (
                ([{"status": "record", "value": "signed"}], "unsupported", ["YNSOFFLINE"]),
                ([{"status": "record_absent"}, {"status": "record", "value": "delegation"}],
                 "evidence_unavailable", ["YNSOFFLINE", "YNSDELEGATION"])):
            with self.subTest(status=status), patch("bsv_direct_lookup.wasm_state", side_effect=replies) as call:
                root = "a" * 64
                result = _open_lease_record(None, root, "www", "A", "record", ("policy", "cut"))
                self.assertEqual(result, {"status": status})
                self.assertEqual([request.kwargs["key"]["kind"] for request in call.call_args_list], kinds)
                self.assertTrue(all(request.kwargs["root"] == root for request in call.call_args_list))


class SharedCoverageTests(unittest.TestCase):
    def test_reference_requires_the_verified_block_and_transaction_position(self):
        from hashlib import sha256

        header = bytes(80)
        block_hash = sha256(sha256(header).digest()).digest()[::-1].hex()
        blocks = [{"header_hex": header.hex(), "transactions": ["abcd", "ef"]}]
        proved = [{"block_hash": block_hash, "position": 0, "transaction_hex": "abcd"}]
        compact = compact_coverage(blocks, proved)
        self.assertEqual(expand_coverage(compact, proved), blocks)
        with self.assertRaisesRegex(ValueError, "claimed block position"):
            expand_coverage(compact, [{**proved[0], "position": 1}])
        with self.assertRaisesRegex(ValueError, "claimed block position"):
            expand_coverage(compact, [{**proved[0], "block_hash": "1" * 64}])


@unittest.skipUnless(all(os.getenv(name) for name in ENV), "requires node export and locally approved inputs")
class DirectFixedZoneReplay(unittest.TestCase):
    def test_mined_delivery_record_and_exact_expiry(self):
        evidence, view_digest, checkout, manifest, manifest_digest = map(os.environ.__getitem__, ENV)
        evidence = Path(evidence)
        zone_args = ("--manifest", manifest, "--manifest-sha256", manifest_digest)
        trust_args = ("--checkout", checkout, "--approved-view", str(evidence / "view.json"),
                      "--view-sha256", view_digest)
        trusted = json.loads((evidence / "view.json").read_bytes())
        wasm = SimpleNamespace(manifest=manifest, manifest_sha256=manifest_digest)

        def run(*args, check=True):
            return subprocess.run([sys.executable, str(RUNNER), *map(str, args)], capture_output=True,
                                  timeout=90, check=check)

        with TemporaryDirectory(prefix="yns-direct-zone-") as directory:
            work = Path(directory)
            records = work / "records.json"
            records.write_text('[{"key":{"relative":"www","kind":"A"},"value":"192.0.2.45"}]')
            proof = work / "proof.json"
            zone = json.loads(run("zone", *zone_args, "--records", records).stdout)
            proof.write_text(json.dumps(zone["proof"]))
            record_set = json.loads(records.read_bytes())
            policy = wasm_state(wasm, "prove_zone_record", records=record_set,
                                key={"relative": "@", "kind": "YNSOFFLINE"})
            cut = wasm_state(wasm, "prove_zone_record", records=record_set,
                             key={"relative": "www", "kind": "YNSDELEGATION"})
            initial_pin = yns_namespace.FOURTHGRAPH_REVISION
            for phase, height, status in (("settlement", 112, "current"), ("expiry", 132, "expired")):
                with self.subTest(phase=phase):
                    args = (*trust_args, "--phase", phase)
                    path = work / f"{phase}.json"
                    packed = run("pack", *args, "--evidence", evidence / "evidence.json",
                                 "--record-proof", proof).stdout
                    path.write_bytes(packed)
                    result = json.loads(run("verify", *args, *zone_args, "--payload", path).stdout)
                    self.assertEqual((result["status"], result["height"]), (status, height))
                    self.assertEqual((result["lease_satoshis"], result["lease"]["expiry_height"]), (22000, 132))
                    self.assertEqual(result["lease"]["zone_root"], zone["zone"])
                    self.assertEqual(result["position"], [112, 1])
                    self.assertEqual([entry["operation"] for entry in result["receipts"]], ["open", "bid", "settle"])
                    self.assertLess(result["shared_context_bytes"], MAX_CONTEXT_BYTES)
                    self.assertGreater(result["full_hex_context_bytes"], MAX_CONTEXT_BYTES)
                    target = trusted["views"][phase]["target"]
                    chain = {"profile": DIRECT_PROFILE, "rules": DIRECT_RULES, "fourthgraph": checkout,
                             "chain": trusted["genesis"], "root_outpoint": trusted["root_outpoint"],
                             "view": {"target": target, "height": height, "checkpoint": trusted["checkpoint"],
                                      "headers": trusted["headers"][:height - trusted["checkpoint"]["height"]],
                                      "transaction_counts": trusted["transaction_counts"]}}
                    context = {"profile": DIRECT_PROFILE, "route": json.loads(packed),
                               "policy": policy, "cut": cut}
                    online = direct_verify(wasm, chain, "www.mo", "A", context)
                    self.assertEqual((online["target"], online["height"]), (target, height))
                    self.assertEqual(online["lease"], result["lease"])
                    self.assertEqual(yns_namespace.FOURTHGRAPH_REVISION, initial_pin)
                    if status == "current":
                        self.assertEqual(result["record"], {"status": "record", "value": "192.0.2.45"})
                        self.assertEqual((online["status"], online["value"]), ("record", "192.0.2.45"))
                        for guard in ("policy", "cut"):
                            invalid_guard = {**context, guard: zone["proof"]}
                            self.assertEqual(direct_verify(wasm, chain, "www.mo", "A", invalid_guard),
                                             {"status": "evidence_unavailable", "target": target, "height": height})
                        invalid = run("verify", *args, *zone_args, "--payload", path,
                                      "--label", "mi", check=False)
                        self.assertNotEqual(invalid.returncode, 0)
                        self.assertEqual(invalid.stdout, b"")
                        self.assertIn(b"Path route", invalid.stderr)
                    else:
                        self.assertNotIn("record", result)
                        self.assertEqual(online["status"], "expired")
                        self.assertNotIn("value", online)


if __name__ == "__main__":
    unittest.main()
