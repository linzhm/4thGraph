"""Collect signed direct evidence from two Overlays and verify after shutdown."""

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

from bsv_direct_compact import CompactProvenance
from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES, direct_signed_authority, direct_verify
from bsv_offchain_resolution import prove_record, sign_records
from bsv_zone_io import decode, json_bytes, read_bounded
from test_bsv_direct_online_regtest import _view_prefix
from test_bsv_signed_direct_delegation_regtest import APEX, COMPACT_ENV, ENV, QUERY, RUNNER
from test_bsv_signed_overlay_regtest import MIRROR, OLD, _host, _key, _stop, _submit
from test_bsv_signed_overlay_transfer_regtest import _reload
from yns_offchain_wire import sign_authorization


ROOT = Path(__file__).resolve().parents[1]
HISTORICAL = ROOT / "fourthgraph" / "namespace" / "bsv_self_verifying_lookup.py"
VALUE = "192.0.2.48"


@unittest.skipUnless(os.getenv("YNS_TEST_DIRECT_HISTORICAL_EVIDENCE") == "1"
                     and all(os.getenv(key) for key in (*ENV, *COMPACT_ENV)),
                     "requires opt-in and pinned signed P1 evidence, verifier and Overlay package")
class DirectHistoricalEvidenceRegtest(unittest.TestCase):
    def test_signed_compact_parent_is_portable_after_both_providers_stop(self):
        directory, digest, checkout, manifest, manifest_digest, _ = map(os.environ.__getitem__, ENV)
        receipt, journal, host, host_sha256, image_id = map(os.environ.__getitem__, COMPACT_ENV)
        fixture = Path(directory)
        raw_view = read_bounded(fixture / "view.json", 1024 * 1024)
        self.assertEqual(sha256(raw_view).hexdigest(), digest)
        export = decode(raw_view)
        wasm = SimpleNamespace(manifest=Path(manifest), manifest_sha256=manifest_digest)
        pins = CompactProvenance(Path(host), host_sha256, image_id)

        def approval(phase):
            return {"profile": DIRECT_PROFILE, "chain": export["genesis"], "rules": DIRECT_RULES,
                    "root_outpoint": export["root_outpoint"], "view": _view_prefix(export, phase),
                    "manifest": manifest, "manifest_sha256": manifest_digest, "fourthgraph": checkout}

        with TemporaryDirectory(prefix="yns-direct-historical-") as temp, ExitStack() as stack:
            work = Path(temp)
            selected = approval("current")
            view = selected["view"]
            local, other_view = work / "local-approval.json", work / "other-approval.json"
            local.write_bytes(json_bytes(selected))
            other_view.write_bytes(json_bytes(approval("child_transfer")))
            admission = work / "child.beef"
            packed = subprocess.run(
                [sys.executable, str(RUNNER), "pack", "--phase", "current", "--checkout", checkout,
                 "--evidence", str(fixture / "evidence.json"), "--approved-view", str(fixture / "view.json"),
                 "--view-sha256", digest, "--admission-out", str(admission),
                 "--parent-receipt", receipt, "--parent-journal", journal],
                check=True, capture_output=True, timeout=90,
            )
            payload = decode(packed.stdout)
            head = direct_signed_authority(direct_verify(
                wasm, selected, **QUERY, payload=payload, compact_provenance=pins,
            ))
            authorization = sign_authorization(head.policy_value, head.context, _key(12))

            def signed_record(records, sequence):
                return {"authorization": authorization,
                        "snapshot": sign_records(wasm, APEX, head.policy_value, authorization, records,
                                                 sequence=sequence, not_before=1001, not_after=1020,
                                                 ttl=15, agent_key=_key(14)),
                        "proof": prove_record(wasm, APEX, **QUERY, records=records)}

            def provider(packet):
                chain = {key: selected[key] for key in ("profile", "chain", "rules", "root_outpoint", "view")}
                return chain | {"domain": "mo", **QUERY, "payload": payload, "signed_record": packet}

            packet = signed_record([{"key": {"relative": "api", "kind": "A"}, "value": VALUE}], 1)
            configs = {OLD: work / "publisher", MIRROR: work / "mirror"}
            servers, addresses, sources = {}, {}, {}
            for origin, location in configs.items():
                process, address = _host(stack, location, provider(packet))
                servers[origin], addresses[origin] = process, address
                self.assertEqual(_submit(address, admission.read_bytes().hex())["outputsToAdmit"], [0])
                sources[origin] = work / f"{location.name}-sources.json"
                sources[origin].write_bytes(json_bytes({origin: address}))
            self.assertNotEqual(addresses[OLD], addresses[MIRROR])
            self.assertNotEqual(servers[OLD].pid, servers[MIRROR].pid)

            def run(evidence, approval_path=local, *, extra=(), compact=True, cwd=work):
                command = [sys.executable, "-B", str(HISTORICAL), "--local-approval", str(approval_path),
                           "--evidence", str(evidence), "--apex", APEX, "--name", QUERY["name"],
                           "--kind", QUERY["kind"], "--utc-lower", "1004", "--utc-upper", "1004", *extra]
                if compact:
                    command.append("--compact-provenance")
                return subprocess.run(command, capture_output=True, cwd=cwd, timeout=60)

            def verified(process):
                self.assertEqual(process.returncode, 0, process.stderr.decode(errors="replace"))
                return decode(process.stdout)

            def check(result, status, value):
                self.assertEqual((result["status"], result.get("value"), result["height"], result["target"],
                                  result["control_outpoint"]),
                                 (status, value, view["height"], view["target"], head.control_outpoint))
                self.assertEqual(result["verification_scope"], "historical")
                self.assertEqual(result["snapshot_existence_at_time"], "not_proven")
                self.assertNotIn("ttl", result)

            captures, observations = {}, {}

            def collect(origin, label, status, value):
                destination = work / f"{label}.json"
                result = verified(run(destination, extra=("--collect-from", origin, "--sources", str(sources[origin]))))
                check(result, status, value)
                body = read_bounded(destination, 4 * 1024 * 1024)
                self.assertEqual(result["evidence_sha256"], sha256(body).hexdigest())
                captures[label] = destination
                observations[label] = {"origin": origin, "collected": result, "bundle_bytes": len(body)}

            collect(OLD, "first-provider", "record", VALUE)
            collect(MIRROR, "second-provider", "record", VALUE)
            empty = signed_record([], 2)
            _reload(servers[MIRROR], configs[MIRROR], provider(empty), status="view_activated", target=view["target"])
            collect(MIRROR, "signed-absence", "record_absent", None)
            for process in servers.values():
                _stop(process)
                self.assertIsNotNone(process.poll())
            existing = captures["first-provider"]
            before = read_bounded(existing, 4 * 1024 * 1024)
            repeated = run(existing, extra=("--collect-from", OLD, "--sources", str(sources[OLD])))
            self.assertEqual(repeated.returncode, 2)
            self.assertIn(b"choose a new evidence file", repeated.stderr)
            self.assertEqual(read_bounded(existing, 4 * 1024 * 1024), before)

            def cold(evidence, approval_path=local, *, compact=True):
                with TemporaryDirectory(dir=work, prefix="offline-process-") as isolated:
                    result = run(evidence, approval_path, compact=compact, cwd=isolated)
                    self.assertEqual(list(Path(isolated).iterdir()), [])
                    return result

            for label, evidence in captures.items():
                with self.subTest(bundle=label):
                    offline = verified(cold(evidence))
                    self.assertEqual(offline, observations[label]["collected"])
                    observations[label]["offline"] = offline

            original = decode(read_bounded(captures["first-provider"], 4 * 1024 * 1024))
            self.assertIn("record", original)
            missing = work / "missing-packet.json"
            missing.write_bytes(json_bytes({key: value for key, value in original.items() if key != "record"}))
            result = verified(cold(missing))
            self.assertEqual(result["status"], "evidence_unavailable")
            self.assertNotIn("value", result)
            delegation = original["route"]["delegation"]
            self.assertGreater(len(delegation["blocks"]), 1)
            altered = work / "truncated-coverage.json"
            route = original["route"] | {"delegation": delegation | {"blocks": delegation["blocks"][:-1]}}
            altered.write_bytes(json_bytes(original | {"route": route}))
            for label, process in (
                ("wrong_view", cold(captures["first-provider"], other_view)),
                ("omitted_coverage", cold(altered)),
                ("unapproved_compact", cold(captures["first-provider"], compact=False)),
            ):
                with self.subTest(rejected=label):
                    if process.returncode == 0:
                        refused = verified(process)
                        self.assertEqual(refused["status"], "evidence_unavailable")
                        self.assertNotIn("value", refused)
                    else:
                        self.assertEqual(process.returncode, 2, process.stderr.decode(errors="replace"))
                        self.assertFalse(process.stdout.strip())
            if path := os.getenv("YNS_DIRECT_HISTORICAL_EVIDENCE_REPORT"):
                with Path(path).open("xb") as output:
                    report = {"scope": "approved native export and two independent loopback Overlay processes",
                              "approved_view_bytes": len(json_bytes(view)), "local_approval_bytes": local.stat().st_size,
                              "observations": observations, "negative_results": [
                                  "existing_capture", "missing_signed_packet", "wrong_view",
                                  "omitted_coverage", "unapproved_compact"]}
                    output.write(json_bytes(report) + b"\n")
