"""Follow a real competing BSV regtest branch through three local Overlays."""

from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_bsv_direct_overlay_recovery_regtest import DRIVER, _applied_anchor, _chain, _route_question, _wait_event
from test_bsv_signed_direct_delegation_regtest import APEX, QUERY, RUNNER
from test_bsv_signed_overlay_regtest import MIRROR, NEW, OLD, _host, _key, _stop, _submit, view_binding
from bsv_direct_lookup import direct_verify
from bsv_mosaic_yns_client import YnsClient
from bsv_node_view import LocalNodeView
from bsv_offchain_resolution import sign_records
from bsv_signed_overlay_backend import SignedOverlayBackend
from bsv_signed_overlay_client import loopback_lookup
from bsv_signed_zone_discovery import NSCache
from bsv_zone_io import json_bytes, save_atomic
from yns_cache import CachePolicy
from yns_offchain_watermark import SnapshotWatermarks
from yns_offchain_wire import sign_authorization
from yns_online_policy import OnlinePolicy, OnlinePolicyError


ENV = ("YNS_DIRECT_EXPORT_CHECKOUT", "YNS_DIRECT_FOURTHGRAPH", "YNS_DIRECT_ZONE_MANIFEST",
       "YNS_DIRECT_ZONE_MANIFEST_SHA256", "YNS_OVERLAY_PACKAGE_DIR")


def _publish_archive(config, directory, wasm, sequence, value):
    backend = SignedOverlayBackend(config, directory)
    authority = backend.authority
    authorization = sign_authorization(authority.policy_value, authority.context, _key(13))
    records = [{"key": {"relative": "api", "kind": "A"}, "value": value}]
    snapshot = sign_records(wasm, APEX, authority.policy_value, authorization, records,
                            sequence=sequence, not_before=1001, not_after=1020, ttl=15, agent_key=_key(14))
    return backend.run("import", {"archive": {"authorization": authorization, "snapshot": snapshot, "records": records}})


@unittest.skipUnless(os.getenv("YNS_TEST_LIVE_OVERLAY_REORG") == "1" and all(os.getenv(key) for key in ENV),
                     "requires explicit Apple Container regtest opt-in and pinned producer, verifier, WASM and Overlay")
class DirectOverlayLiveReorg(unittest.TestCase):
    def test_running_overlay_rejects_old_branch_and_recovers_reconfirmed_lease(self):
        from bsv_overlay_node_approval import NodeApprovalPublisher, read_overlay_approval
        from research.live_direct_reorg_fixture import exercise_live_direct_reorg

        producer, checkout, manifest, manifest_digest, _ = map(os.environ.__getitem__, ENV)
        producer = Path(producer).resolve()
        wasm = SimpleNamespace(manifest=Path(manifest), manifest_sha256=manifest_digest)

        with TemporaryDirectory(prefix="yns-live-overlay-reorg-") as temp, ExitStack() as stack:
            work = Path(temp)
            approval, stage, sources = (work / filename for filename in ("approval.json", "stage.json", "sources.json"))
            recipient, stale, fresh = (work / name for name in ("recipient", "stale", "fresh"))
            env = {"YNS_OVERLAY_LIVE_APPROVAL": "1", "YNS_OVERLAY_RECOVERY_VIEW": str(approval),
                   "YNS_OVERLAY_RECOVERY_STAGE": str(stage)}
            # Freeze the resolver clock to exercise revocation while the old
            # record would still be cached. The host's approval lease uses real time.
            policy = OnlinePolicy(clock=lambda: 0, utc=lambda: (1004, 1004), max_view_age=300,
                                  max_utc_width=0, clock_slack=0)
            rpc_samples, traffic, observations, runtimes = [], [], {}, {}
            adapter = publisher = receiver = endpoint = old_endpoint = client = None
            old_config = old_reply = old_ticket = old_raw = old_event = None
            disconnected = None
            phase = raw_rpc = None

            def send(_origin, question):
                reply = loopback_lookup(endpoint, question)
                traffic.append({"operation": question["query"]["operation"], "target": question["query"]["target"],
                                "request_bytes": reply["requestBytes"], "response_bytes": reply["responseBytes"]})
                return reply

            def make_client(db):
                return YnsClient(wasm, send=send, allowed_origins=[OLD], ns_cache=NSCache(),
                                 watermarks=SnapshotWatermarks(work / db), cache_policy=CachePolicy(600, 5, 600),
                                 online_policy=policy)

            def assert_record(result, value, event):
                self.assertEqual((result["status"], result["value"], result["target"], result["height"],
                                  result["control_outpoint"]),
                                 ("record", value, event["target"], event["height"], f"{event['txid']}:{event['vout']}"))

            def rpc(method, *args):
                if phase == "disconnected" and method == "getblockhash" and "tip_change_fence" not in observations:
                    # The adapter has read a changed tip but has not requested
                    # the replacement headers or approved the replacement view.
                    with self.assertRaises(OnlinePolicyError):
                        policy.finish(old_ticket)
                    response = loopback_lookup(endpoint, _route_question(old_config["view"]))
                    self.assertEqual(response["outputs"], [])
                    observations["tip_change_fence"] = {"old_ticket_revoked": True, "old_route_outputs": 0}
                raw = raw_rpc(method, *(str(arg).lower() if type(arg) is bool else arg for arg in args))
                rpc_samples.append({"phase": phase, "method": method, "cli_stdout_bytes": len(raw.encode())})
                return json.loads(raw) if method == "getblockchaininfo" or (
                    method == "getblockheader" and args[1] is True) else raw.strip()

            def make_config(source, chain, label):
                view_path, admission = source / "view.json", work / f"{label}.beef"
                packed = subprocess.run(
                    [sys.executable, str(RUNNER), "pack", "--phase", "child_transfer", "--checkout", checkout,
                     "--evidence", str(source / "evidence.json"), "--approved-view", str(view_path),
                     "--view-sha256", sha256(view_path.read_bytes()).hexdigest(), "--admission-out", str(admission)],
                    check=True, capture_output=True, timeout=90)
                config = chain | {"domain": "mo", **QUERY, "payload": json.loads(packed.stdout),
                    "zone_store": {"fourthgraph": checkout, "manifest": manifest, "manifest_sha256": manifest_digest,
                                   "store": "signed-zone.sqlite", "time_low": 1004, "time_high": 1004}}
                return config, admission.read_bytes().hex()

            def observe(label, node, evidence_dir, event):
                nonlocal phase, raw_rpc, adapter, publisher, receiver, endpoint, old_endpoint, client
                nonlocal old_config, old_reply, old_ticket, old_raw, old_event, disconnected
                phase, raw_rpc = label, node
                if label == "original":
                    old_chain = _chain(json.loads((evidence_dir / "view.json").read_bytes()), "child_transfer")
                    base = {k: v for k, v in old_chain.items() if k != "view"} | {"fourthgraph": checkout}
                    adapter = LocalNodeView(policy=policy, rpc=rpc, chain_config=base,
                                            checkpoint=old_chain["view"]["checkpoint"],
                                            readiness=lambda info: info.get("chain") == "regtest" and
                                            info.get("initialblockdownload", False) is False)
                    publisher = NodeApprovalPublisher(adapter, approval, lease_ms=60_000)
                    old_config, admission = make_config(evidence_dir, old_chain, label)
                    old_raw = json.loads((evidence_dir / "evidence.json").read_bytes())["events"]["child_transfer"]["transaction_hex"]
                    old_event = event

                started = monotonic()
                result = publisher.poll()
                self.assertEqual((result["status"], result["target"], result["height"]),
                                 ("approved", event["target"], event["height"]))
                selected_view, _ = read_overlay_approval(approval)
                runtimes[label] = {"approval_ms": round((monotonic() - started) * 1000, 3)}

                if label == "original":
                    self.assertEqual(selected_view, old_config["view"])
                    with patch.dict(os.environ, env):
                        receiver, endpoint = _host(stack, recipient, old_config)
                    _, old_endpoint = _host(stack, stale, old_config)
                    for address, directory in ((endpoint, recipient), (old_endpoint, stale)):
                        self.assertEqual(_submit(address, admission)["outputsToAdmit"], [0])
                        self.assertEqual(_publish_archive(old_config, directory, wasm, 1, "192.0.2.91")["status"], "accepted")
                    old_reply = loopback_lookup(old_endpoint, _route_question(old_config["view"]))
                    self.assertEqual(len(old_reply["outputs"]), 1)
                    client = make_client("resolver.sqlite")
                    result = adapter.resolve(client, QUERY)
                    assert_record(result, "192.0.2.91", event)
                    observations["original"] = result | {"lookups": list(traffic)}
                    traffic.clear()
                    self.assertEqual(adapter.resolve(client, QUERY)["ns_source"], "cache")
                    self.assertEqual(traffic, [])
                    old_ticket, _ = policy.begin(view_binding(old_config))
                    return

                if label == "before_reorg":
                    # Seeding the competing node can outlast the original
                    # approval lease. Recheck the old answer before submission.
                    self.assertEqual(selected_view, old_config["view"])
                    response = loopback_lookup(endpoint, _route_question(selected_view))
                    self.assertEqual(response["outputs"], old_reply["outputs"])
                    assert_record(adapter.resolve(client, QUERY), "192.0.2.91", event)
                    traffic.clear()
                    self.assertEqual(adapter.resolve(client, QUERY)["ns_source"], "cache")
                    self.assertEqual(traffic, [])
                    old_ticket, _ = policy.begin(view_binding(old_config))
                    policy.finish(old_ticket)
                    observations[label] = {"old_route_outputs": 1, "old_ticket_valid": True}
                    return

                self.assertEqual(loopback_lookup(endpoint, _route_question(old_config["view"]))["outputs"], [])
                self.assertEqual(loopback_lookup(old_endpoint, _route_question(old_config["view"])), old_reply)
                result = adapter.resolve(client, QUERY)
                self.assertEqual((result["status"], result["target"]), ("evidence_unavailable", event["target"]))
                self.assertNotIn("value", result)

                if label == "disconnected":
                    self.assertIn("tip_change_fence", observations)
                    disconnected = event
                    observations[label] = result | {"lookups": list(traffic)}
                    traffic.clear()
                    return

                self.assertEqual(label, "reconfirmed")
                new_chain = _chain(json.loads((evidence_dir / "view.json").read_bytes()), "child_transfer")
                self.assertEqual(selected_view, new_chain["view"])
                new_config, admission = make_config(evidence_dir, new_chain, label)
                new_raw = json.loads((evidence_dir / "evidence.json").read_bytes())["events"]["child_transfer"]["transaction_hex"]
                self.assertEqual(new_raw, old_raw)
                self.assertGreater(event["height"], disconnected["height"])
                self.assertNotEqual(event["merkle_root"], old_event["merkle_root"])
                rejected = direct_verify(wasm, new_chain | {"fourthgraph": checkout}, QUERY["name"], QUERY["kind"],
                                         old_reply["outputs"][0]["context"])
                self.assertEqual(rejected["status"], "evidence_unavailable")

                source, source_endpoint = _host(stack, fresh, new_config)
                self.assertEqual(_submit(source_endpoint, admission)["outputsToAdmit"], [0])
                save_atomic(sources, json_bytes({NEW: old_endpoint, MIRROR: source_endpoint}))
                driver_log, driver_error = work / "recovery.stdout", work / "recovery.stderr"
                provider = recipient / "provider.json"
                driver = subprocess.Popen([sys.executable, str(DRIVER), str(provider), str(stage),
                                           str(approval), str(sources), "--interval", "0.5"],
                                          env=dict(os.environ, **env), stdout=stack.enter_context(driver_log.open("wb")),
                                          stderr=stack.enter_context(driver_error.open("wb")))
                stack.callback(_stop, driver)
                target = event["target"]
                missing = _wait_event(driver, driver_log, driver_error, status="evidence_unavailable", target=target)
                self.assertEqual(missing["route"]["origin"], MIRROR)
                self.assertEqual(loopback_lookup(endpoint, _route_question(selected_view))["outputs"], [])
                host_log, host_error = recipient / "host.stdout", recipient / "host.stderr"
                offset = host_log.stat().st_size
                started = monotonic()
                self.assertEqual(_publish_archive(new_config, fresh, wasm, 2, "192.0.2.92")["status"], "accepted")
                prepared = _wait_event(driver, driver_log, driver_error, status="staged", target=target)
                self.assertEqual((prepared["route"]["origin"], prepared["archive"]["origin"], prepared["sequence"]),
                                 (MIRROR, MIRROR, 2))
                _wait_event(receiver, host_log, host_error, status="view_activated", target=target, offset=offset)
                runtimes[label]["archive_publish_to_activation_ms"] = round((monotonic() - started) * 1000, 3)
                self.assertEqual(_applied_anchor(recipient / "overlay.sqlite", f"{event['txid']}:{event['vout']}"),
                                 (1, event["confirmation_height"], event["confirmation_block"]))
                _stop(source)
                traffic.clear()
                started = monotonic()
                result = adapter.resolve(client, QUERY)
                assert_record(result, "192.0.2.92", event)
                runtimes[label]["first_verified_lookup_ms"] = round((monotonic() - started) * 1000, 3)
                observations[label] = result | {"lookups": list(traffic), "recovery": prepared}
                assert_record(adapter.resolve(make_client("cold-resolver.sqlite"), QUERY), "192.0.2.92", event)

            node_fixture = work / "node-fixture"
            node_fixture.mkdir()
            reorg = exercise_live_direct_reorg(node_fixture, producer, observe)
            self.assertEqual(set(observations), {"original", "before_reorg", "tip_change_fence", "disconnected", "reconfirmed"})
            if report := os.getenv("YNS_DIRECT_OVERLAY_LIVE_REORG_REPORT"):
                with Path(report).open("xb") as output:
                    output.write(json_bytes({"scope": "isolated BSV regtest with three loopback Overlay processes",
                                             "node": reorg, "observations": observations,
                                             "node_rpc_cli_samples": rpc_samples, "wall_times": runtimes}))


if __name__ == "__main__":
    unittest.main()
