"""Exercise signed delegated records through the real direct BRC-24 path."""

from base64 import b64decode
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

from test_bsv_direct_online_regtest import _view_prefix
from test_bsv_signed_overlay_regtest import OLD, _host, _key, _submit, view_binding
from test_bsv_signed_overlay_transfer_regtest import _reload
from bsv_direct_compact import CompactProvenance
from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES, direct_signed_authority, direct_verify
from bsv_mosaic_yns_client import YnsClient
from bsv_offchain_resolution import prove_record, sign_records
from bsv_signed_overlay_client import loopback_lookup
from bsv_signed_zone_discovery import NSCache
from bsv_zone_io import decode, json_bytes, read_bounded, record_opening_value, wasm_state
from yns_cache import CachePolicy
from yns_direct_bundle import encode_bytes
from yns_offchain_watermark import SnapshotWatermarks
from yns_offchain_wire import compressed_public_key, public_key_hash160, sign_authorization
from yns_online_policy import OnlinePolicy


ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "research/replay_direct_delegation.py"
ENV = ("YNS_DIRECT_SIGNED_DELEGATION_DIR", "YNS_DIRECT_SIGNED_DELEGATION_VIEW_SHA256", "YNS_DIRECT_FOURTHGRAPH",
       "YNS_DIRECT_ZONE_MANIFEST", "YNS_DIRECT_ZONE_MANIFEST_SHA256", "YNS_OVERLAY_PACKAGE_DIR")
COMPACT_ENV = ("YNS_DIRECT_SIGNED_DELEGATION_PARENT_RECEIPT", "YNS_DIRECT_SIGNED_DELEGATION_PARENT_JOURNAL",
               "YNS_COMPACT_HOST", "YNS_COMPACT_HOST_SHA256", "YNS_COMPACT_IMAGE_ID")
QUERY = {"name": "api.pay.mo", "kind": "A"}
APEX = "pay.mo"


@unittest.skipUnless(all(os.getenv(name) for name in ENV),
                     "requires signed-child node export, approved view and WASM, and pinned Overlay package")
class SignedDirectDelegationRegtest(unittest.TestCase):
    def test_signed_refresh_and_transfer_preserve_the_selected_delegation(self):
        self._exercise()

    @unittest.skipUnless(all(os.getenv(name) for name in COMPACT_ENV),
                         "requires an approved compact parent receipt, journal and verifier")
    def test_compact_parent_signed_refresh_and_transfer_preserve_the_selected_delegation(self):
        receipt, journal, host, host_sha256, image_id = map(os.environ.__getitem__, COMPACT_ENV)
        pins = CompactProvenance(Path(host).resolve(strict=True), host_sha256, image_id)
        self._exercise(parent=(Path(receipt).resolve(strict=True), Path(journal).resolve(strict=True)), pins=pins)

    def _exercise(self, *, parent=None, pins=None):
        directory, digest, checkout, manifest, manifest_digest, _ = map(os.environ.__getitem__, ENV)
        fixture = Path(directory)
        raw_view = (fixture / "view.json").read_bytes()
        self.assertEqual(sha256(raw_view).hexdigest(), digest)
        view = json.loads(raw_view)
        wasm = SimpleNamespace(manifest=Path(manifest), manifest_sha256=manifest_digest)

        def config(phase):
            return {"profile": DIRECT_PROFILE, "chain": view["genesis"], "rules": DIRECT_RULES,
                    "root_outpoint": view["root_outpoint"], "view": _view_prefix(view, phase)}

        def approved(phase, utc=1004):
            policy = OnlinePolicy(clock=lambda: 0, utc=lambda: (utc, utc), max_view_age=300,
                                  max_utc_width=1, clock_slack=0)
            policy.approve(view_binding(config(phase)))
            return policy

        with TemporaryDirectory(prefix="yns-signed-direct-") as directory, ExitStack() as stack:
            work = Path(directory)
            payloads, admissions = {}, {}
            parent_args = [] if parent is None else ["--parent-receipt", str(parent[0]), "--parent-journal", str(parent[1])]
            for phase in ("current", "child_transfer", "expiry"):
                admission = work / f"{phase}.beef"
                packed = subprocess.run(
                    [sys.executable, str(RUNNER), "pack", "--phase", phase, "--checkout", checkout,
                     "--evidence", str(fixture / "evidence.json"), "--approved-view", str(fixture / "view.json"),
                     "--view-sha256", digest, "--admission-out", str(admission), *parent_args],
                    check=True, capture_output=True, timeout=90,
                )
                payloads[phase] = json.loads(packed.stdout)
                admissions[phase] = admission

            def verify(phase, payload):
                return direct_verify(wasm, config(phase) | {"fourthgraph": checkout},
                                     QUERY["name"], QUERY["kind"], payload, compact_provenance=pins)

            def authority(phase, owner):
                result = verify(phase, payloads[phase])
                self.assertEqual(result["status"], "signed")
                proven = direct_signed_authority(result)
                self.assertEqual((proven.domain, proven.effective_expiry_height), (APEX, 132))
                self.assertEqual(public_key_hash160(compressed_public_key(owner)), proven.owner_hash160)
                return proven

            old_owner, new_owner, publisher = _key(12), _key(13), _key(14)
            current, moved = authority("current", old_owner), authority("child_transfer", new_owner)
            self.assertEqual((current.round_id, current.zone_root), (moved.round_id, moved.zone_root))
            self.assertNotEqual(current.control_outpoint, moved.control_outpoint)
            onchain = wasm_state(wasm, "verify_zone_record", root=current.zone_root,
                                 key={"relative": "api", "kind": "A"},
                                 proof=payloads["current"]["delegation"]["zone"]["record"])
            self.assertEqual(record_opening_value(onchain), "192.0.2.47")

            rejected_proofs = {}
            if parent is not None:
                archive = decode(read_bounded(fixture / "evidence.json", 4 * 1024 * 1024))
                receipt_bytes = read_bounded(parent[0], 256)
                journal_bytes = read_bounded(parent[1], 584)
                self.assertEqual((len(receipt_bytes), len(journal_bytes)), (256, 584))
                for payload in payloads.values():
                    compact = payload["delegation"]["parent"]
                    self.assertEqual(b64decode(compact["receipt"], validate=True), receipt_bytes)
                    self.assertEqual(b64decode(compact["journal"], validate=True), journal_bytes)
                route = payloads["current"]["delegation"]
                current_cut = wasm_state(wasm, "prove_zone_record", records=archive["zones"]["parent_current"],
                                         key={"relative": "pay", "kind": "YNSDELEGATION"})
                self.assertNotEqual(route["cut_at_open"], current_cut)
                self.assertGreater(len(route["blocks"]), 1)
                changes = {
                    "current_cut_at_open": {"cut_at_open": current_cut},
                    "old_parent_head": {
                        "parent": route["parent"] | {"lease_outpoint": archive["routes"]["parent"]["settlement_outpoint"]}
                    },
                    "missing_coverage_block": {"blocks": route["blocks"][:-1]},
                }
                for label, update in changes.items():
                    with self.subTest(invalid_compact_parent=label):
                        failure = verify("current", payloads["current"] | {"delegation": route | update})
                        self.assertEqual(failure["status"], "evidence_unavailable")
                        self.assertNotIn("value", failure)
                        rejected_proofs[label] = failure["status"]
                moved_at = config("child_transfer")["view"]["target"]
                previous_view = config("current")["view"]["target"]
                txid = moved.context["outpoint"]["txid"]
                observed = direct_verify(
                    wasm, config("child_transfer") | {"fourthgraph": checkout}, QUERY["name"], QUERY["kind"],
                    payloads["child_transfer"], compact_provenance=pins,
                    spend_claims=[(txid, moved_at), (txid, previous_view)],
                )
                event = archive["events"]["child_transfer"]
                self.assertEqual(observed.pop("lease_spends"), [
                    {"txid": txid, "block_hash": moved_at, "position": event["position"],
                     "spent_outpoint": current.context["outpoint"]},
                ])
                self.assertEqual(direct_signed_authority(observed).control_outpoint, moved.control_outpoint)
                # Keep the old child's confirmed BEEF and extend its proof
                # through the actual block that consumed its output.
                last = payloads["child_transfer"]["delegation"]["blocks"][-1]
                transactions = list(last["transactions"])
                transactions[event["position"]] = encode_bytes(bytes.fromhex(event["transaction_hex"]))
                old_child = route | {"target": moved_at,
                                     "blocks": [*route["blocks"], last | {"transactions": transactions}]}
                rejected = verify("child_transfer", payloads["current"] | {"delegation": old_child})
                self.assertEqual(rejected["status"], "evidence_unavailable")
                self.assertNotIn("value", rejected)
                rejected_proofs["spent_child_head"] = rejected["status"]

            def packet(proven, owner, sequence, value):
                authorization = sign_authorization(proven.policy_value, proven.context, owner)
                records = [{"key": {"relative": "api", "kind": "A"}, "value": value}]
                snapshot = sign_records(wasm, APEX, proven.policy_value, authorization, records,
                                        sequence=sequence, not_before=1001, not_after=1020, ttl=15, agent_key=publisher)
                proof = prove_record(wasm, APEX, QUERY["name"], QUERY["kind"], records)
                return {"authorization": authorization, "snapshot": snapshot, "proof": proof}

            first_packet = packet(current, old_owner, 1, "192.0.2.48")
            fresh_packet = packet(current, old_owner, 2, "192.0.2.49")
            conflicting_packet = packet(current, old_owner, 2, "192.0.2.50")
            transferred_packet = packet(moved, new_owner, 1, "192.0.2.50")

            def provider(phase, signed=None):
                result = config(phase) | {"domain": "mo", **QUERY, "payload": payloads[phase]}
                return result if signed is None else result | {"signed_record": signed}

            provider_dir = work / "provider"
            process, endpoint = _host(stack, provider_dir, provider("current", first_packet))
            self.assertEqual(_submit(endpoint, admissions["current"].read_bytes().hex())["outputsToAdmit"], [0])
            traffic, observations = [], {}

            def send_to(address, origin, question):
                self.assertEqual(origin, OLD)
                reply = loopback_lookup(address, question)
                query = question["query"]
                traffic.append({"operation": query["operation"], "domain": query["domain"], "target": query["target"],
                                "request_bytes": reply["requestBytes"], "response_bytes": reply["responseBytes"],
                                "decoded_bytes": reply["decodedResponseBytes"]})
                return reply

            def client(policy, name, provenance=pins, address=endpoint):
                return YnsClient(wasm, send=lambda origin, question: send_to(address, origin, question),
                                 allowed_origins=[OLD], ns_cache=NSCache(),
                                 watermarks=SnapshotWatermarks(work / name), cache_policy=CachePolicy(30, 5, 30),
                                 online_policy=policy, compact_provenance=provenance)

            policy = approved("current")
            resolver = client(policy, "online.sqlite")

            def reload(phase, signed=None):
                _reload(process, provider_dir, provider(phase, signed), status="view_activated",
                        target=config(phase)["view"]["target"])

            def lookup(stage, phase, *, refresh=False, resolver=resolver):
                start = len(traffic)
                chain = config(phase) | {"fourthgraph": checkout}
                result = resolver.resolve(QUERY | {"refresh": refresh}, chain_config=chain)
                rows = traffic[start:]
                self.assertTrue(all(row["target"] == chain["view"]["target"] for row in rows))
                observations[stage] = {"answer": result, "requests": rows}
                return result

            if parent is not None:
                unapproved = client(approved("current"), "unapproved.sqlite", provenance=None)
                refused = lookup("unapproved_parent", "current", resolver=unapproved)
                self.assertEqual(refused["status"], "evidence_unavailable")
                self.assertNotIn("value", refused)
                self.assertEqual([row["operation"] for row in observations["unapproved_parent"]["requests"]], ["route"])

            first = lookup("first", "current")
            self.assertEqual((first["status"], first["value"], first["sequence"]), ("record", "192.0.2.48", 1))
            self.assertEqual([row["operation"] for row in observations["first"]["requests"]], ["route", "record"])
            self.assertEqual([row["domain"] for row in observations["first"]["requests"]], ["mo", APEX])
            self.assertEqual(lookup("warm", "current")["ns_source"], "cache")
            self.assertFalse(observations["warm"]["requests"])

            reload("current", fresh_packet)
            fresh = lookup("refresh", "current", refresh=True)
            self.assertEqual((fresh["value"], fresh["sequence"], fresh["control_outpoint"]),
                             ("192.0.2.49", 2, current.control_outpoint))
            self.assertEqual([row["operation"] for row in observations["refresh"]["requests"]], ["record"])
            self.assertLess(observations["refresh"]["requests"][0]["response_bytes"],
                            observations["first"]["requests"][0]["response_bytes"])

            for stage, rejected in (("rollback", first_packet), ("conflict", conflicting_packet)):
                reload("current", rejected)
                refused = lookup(stage, "current", refresh=True)
                self.assertEqual(refused["status"], stage)
                self.assertNotIn("value", refused)
                self.assertTrue(observations[stage]["requests"])
                self.assertTrue(all(row["operation"] == "record" for row in observations[stage]["requests"]))
            self.assertNotIn("value", lookup("conflicted_warm", "current"))
            self.assertEqual([row["operation"] for row in observations["conflicted_warm"]["requests"]], ["record"])

            policy.approve(view_binding(config("child_transfer")))
            reload("child_transfer", fresh_packet)
            self.assertEqual(_submit(endpoint, admissions["child_transfer"].read_bytes().hex())["outputsToAdmit"], [0])
            refused = lookup("old_holder", "child_transfer")
            self.assertEqual(refused["status"], "evidence_unavailable")
            self.assertNotIn("value", refused)
            self.assertEqual([row["operation"] for row in observations["old_holder"]["requests"]], ["route", "record"])
            reload("child_transfer")
            missing = lookup("missing_packet", "child_transfer", refresh=True)
            self.assertEqual(missing["status"], "evidence_unavailable")
            self.assertNotIn("value", missing)

            reload("child_transfer", transferred_packet)
            second = lookup("new_holder", "child_transfer", refresh=True)
            self.assertEqual((second["status"], second["value"], second["sequence"], second["control_outpoint"]),
                             ("record", "192.0.2.50", 1, moved.control_outpoint))
            if parent is not None:
                cold_transferred = client(approved("child_transfer"), "after-transfer.sqlite")
                cold = lookup("cold_after_transfer", "child_transfer", resolver=cold_transferred)
                self.assertEqual((cold["status"], cold["value"], cold["control_outpoint"]),
                                 ("record", "192.0.2.50", moved.control_outpoint))
                self.assertEqual([row["operation"] for row in observations["cold_after_transfer"]["requests"]],
                                 ["route", "record"])
                if os.getenv("YNS_DIRECT_SIGNED_DELEGATION_COMPACT_MANAGED") == "1":
                    from unittest.mock import patch

                    from bsv_signed_overlay_backend import SignedOverlayBackend
                    from bsv_zone_io import save_atomic
                    from test_bsv_direct_overlay_recovery_regtest import _applied_anchor

                    managed_dir = work / "managed"
                    managed_dir.mkdir()
                    managed_config = provider("child_transfer") | {
                        "zone_store": {"fourthgraph": checkout, "manifest": manifest, "manifest_sha256": manifest_digest,
                                       "store": "signed-zone.sqlite", "time_low": 1004, "time_high": 1004}
                    }
                    backend = SignedOverlayBackend(managed_config, managed_dir)
                    self.assertEqual(backend.authority.control_outpoint, moved.control_outpoint)

                    def archive(packet, value):
                        return {"archive": {"authorization": packet["authorization"], "snapshot": packet["snapshot"],
                                            "records": [{"key": {"relative": "api", "kind": "A"}, "value": value}]}}

                    with self.assertRaises(ValueError):
                        backend.run("import", archive(fresh_packet, "192.0.2.49"))
                    imported = backend.run("import", archive(transferred_packet, "192.0.2.50"))
                    self.assertEqual(imported["status"], "accepted")
                    approval, stage = work / "approved.json", work / "stage.json"
                    view_at_transfer = config("child_transfer")["view"]
                    save_atomic(approval, json_bytes(view_at_transfer))
                    options = {"YNS_OVERLAY_RECOVERY_VIEW": str(approval), "YNS_OVERLAY_RECOVERY_STAGE": str(stage),
                               "YNS_OVERLAY_LIVE_APPROVAL": "0"}
                    with patch.dict(os.environ, options):
                        _, managed_address = _host(stack, managed_dir, managed_config, resume=True)
                    self.assertEqual(_applied_anchor(managed_dir / "overlay.sqlite", moved.control_outpoint),
                                     (1, view_at_transfer["height"], view_at_transfer["target"]))
                    managed = client(approved("child_transfer"), "managed.sqlite", address=managed_address)
                    served = lookup("managed_cold_after_transfer", "child_transfer", resolver=managed)
                    self.assertEqual((served["status"], served["value"], served["control_outpoint"]),
                                     ("record", "192.0.2.50", moved.control_outpoint))
                    self.assertEqual([row["operation"] for row in observations["managed_cold_after_transfer"]["requests"]],
                                     ["route", "record"])
            at_deadline = client(approved("child_transfer", utc=1020), "deadline.sqlite")
            overdue = lookup("utc_deadline", "child_transfer", resolver=at_deadline)
            self.assertEqual(overdue["status"], "evidence_unavailable")
            self.assertNotIn("value", overdue)

            policy.approve(view_binding(config("expiry")))
            reload("expiry", transferred_packet)
            expired = lookup("parent_expiry", "expiry")
            self.assertEqual((expired["status"], expired["height"]), ("expired", 132))
            self.assertNotIn("value", expired)
            self.assertEqual([row["operation"] for row in observations["parent_expiry"]["requests"]], ["route"])
            report_env = ("YNS_DIRECT_SIGNED_DELEGATION_REPORT" if parent is None
                          else "YNS_DIRECT_SIGNED_DELEGATION_COMPACT_REPORT")
            if report := os.getenv(report_env):
                receipt = {"views": view["views"], "observed": observations}
                if parent is not None:
                    receipt.update(
                        rejected_proofs=rejected_proofs,
                        parent_receipt_sha256=sha256(receipt_bytes).hexdigest(),
                        parent_journal_sha256=sha256(journal_bytes).hexdigest(),
                        image_id=pins.image_id,
                        context_json_bytes={phase: len(json_bytes(payload)) for phase, payload in payloads.items()},
                        approved_view_json_bytes={phase: len(json_bytes(config(phase)["view"])) for phase in payloads},
                    )
                with Path(report).open("x", encoding="utf-8") as output:
                    json.dump(receipt, output, indent=2)


if __name__ == "__main__":
    unittest.main()
