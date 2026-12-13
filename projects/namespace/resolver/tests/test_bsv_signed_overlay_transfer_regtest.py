"""Exercise the transfer of a signed Zone across three local Overlay services."""

from base64 import b64encode
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
from signal import SIGHUP
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, monotonic_ns, sleep
from types import SimpleNamespace
import unittest

from test_bsv_signed_overlay_regtest import DOMAIN, MIRROR, NAME, NEW, OLD, REQUIRED, _host, _key, _stop, _submit, approved_policy, view_binding

from bsv_mosaic_yns_client import YnsClient
from bsv_self_verifying_lookup import make_evidence, verify_historical_evidence
from bsv_signed_overlay_backend import SignedOverlayBackend
from bsv_signed_overlay_client import SERVICE, loopback_lookup, reconcile
from bsv_signed_zone_discovery import INDEX_KEY, NSCache, format_ynsindex
from bsv_zone_io import json_bytes, save_atomic, wasm_state as _wasm
from yns_cache import CachePolicy
from yns_offchain_signer import SnapshotSigner
from yns_offchain_watermark import SnapshotWatermarks
from yns_offchain_wire import compressed_public_key, make_policy, sign_authorization
from zone_regtest import CHILD_BIDDER_SCALAR, run


NOW = {"time_low": 1004, "time_high": 1004}
ORIGINS = (OLD, NEW, MIRROR)
QUERY = {"name": NAME, "kind": "A"}


def _policy(agent):
    return make_policy(agent_pubkey=compressed_public_key(agent), not_before=1000, policy_not_after=1050,
                       max_record_lifetime=30, max_advertised_ttl=20, record_types=["A"])


def _provider_config(history, snapshot, checkout, wasm):
    view = {field: snapshot[field] for field in ("checkpoint", "headers", "transaction_counts", "target", "height")}
    config = {"fourthgraph": str(checkout), "manifest": str(wasm.manifest), "manifest_sha256": wasm.manifest_sha256,
              "view": view, "root_outpoint": history["parent"]["root_outpoint"],
              "rules": history["rules"], "chain": history["chain_id"]}
    parent, child = (snapshot[role] for role in ("parent", "child"))
    route = {role: {field: value for field, value in snapshot[role].items() if field != "records"}
             for role in ("parent", "child")}
    route["policy"] = _wasm(wasm, "prove_leased_zone", name=DOMAIN, kind="YNSOFFLINE",
                            parent_records=parent["records"], child_records=child["records"])
    index = _wasm(wasm, "prove_zone_record", records=child["records"], key=INDEX_KEY)
    return {"chain_config": config, "route": route, "index_proof": index, **NOW}


def _archive(wasm, signer, head, owner, agent, value, *, publication_id, outpoint=None, policy=None, cert=None):
    records = [{"key": {"relative": "api", "kind": "A"}, "value": value}]
    context = head.context if outpoint is None else head.context | {"outpoint": outpoint}
    policy = head.policy_value if policy is None else policy
    if cert is None:
        cert = sign_authorization(policy, context, owner)
    root = _wasm(wasm, "zone_root", records=records)["zone"]
    snapshot = signer.prepare(policy, context, head.owner_hash160, cert, publication_id=publication_id, zone_root=root,
                              not_before=1000, not_after=1010, ttl=8, agent_key=agent, **NOW)
    return json_bytes({"authorization": cert, "snapshot": snapshot, "records": records})


def _reload(process, directory, config, *, status, target):
    log_path = directory / "host.stdout"
    start = log_path.stat().st_size
    save_atomic((directory / "provider.json").resolve(), json_bytes(config))
    process.send_signal(SIGHUP)
    deadline = monotonic() + 30
    while process.poll() is None and monotonic() < deadline:
        with log_path.open("rb") as log:
            log.seek(start)
            tail = log.read()
        for line in tail.split(b"\n")[:-1]:
            event = json.loads(line)
            if event.get("status") in {"view_activated", "view_rejected"}:
                if (event["status"], event["target"]) != (status, target):
                    raise AssertionError(f"unexpected view switch: {event}")
                return event
        sleep(0.05)
    raise RuntimeError((directory / "host.stderr").read_text(errors="replace")[-4000:])


def _atomic_successor(current, successor):
    # Only the inputs carry inclusion proofs, so the SDK can verify the
    # exact same subject against either approved chain view.
    script = """
const { createRequire } = require('node:module')
const { readFileSync } = require('node:fs')
const { resolve } = require('node:path')
const load = createRequire(resolve(process.env.YNS_OVERLAY_PACKAGE_DIR, 'package.json'))
const { Transaction } = load('@bsv/sdk')
const { current, successor, txid } = JSON.parse(readFileSync(0, 'utf8'))
const transaction = Transaction.fromHexBEEF(successor, txid)
delete transaction.merklePath
for (const input of transaction.inputs) {
  input.sourceTransaction = Transaction.fromHexBEEF(current, input.sourceTXID)
}
process.stdout.write(transaction.toHexAtomicBEEF())
"""
    request = {"current": current["beef"], "successor": successor["beef"],
               "txid": successor["lease_outpoint"]["txid"]}
    result = subprocess.run(["node", "-e", script], input=json.dumps(request), text=True,
                            stdout=subprocess.PIPE, check=True, timeout=15)
    return result.stdout


def _question(head, operation, **fields):
    return {"service": SERVICE, "query": {"domain": DOMAIN, "target": head.target, "height": head.height,
                                          "operation": operation, **fields}}


@unittest.skipUnless(os.getenv("YNS_OVERLAY_PACKAGE_DIR") and all(os.getenv(field) for field in REQUIRED),
                     "provide the Overlay package, regtest paths and local namespace pair/Lease manifest approvals")
class SignedOverlayTransferRegtest(unittest.TestCase):
    def test_mirror_recovers_with_the_new_holder_and_rejects_the_old_packet(self):
        checkout, binary, manifest = (Path(os.environ[field]).resolve() for field in REQUIRED[:3])
        pin = os.environ[REQUIRED[3]]
        self.assertEqual(sha256(manifest.read_bytes()).hexdigest(), pin)
        wasm = SimpleNamespace(manifest=manifest, manifest_sha256=pin)
        old_owner, new_owner, old_agent, new_agent = map(_key, (CHILD_BIDDER_SCALAR, 27, 35, 36))
        with TemporaryDirectory(prefix="yns-overlay-transfer-") as name, ExitStack() as stack:
            work = Path(name)
            node = work / "node"
            node.mkdir()
            providers, processes, addresses, configs = {}, {}, {}, {}
            directories = dict(zip(ORIGINS, (work / "old", work / "new", work / "mirror"), strict=True))
            traffic, attempts, phases = [], [], {}
            signer_path = work / "publisher.sqlite"
            signer = SnapshotSigner.create(signer_path)
            next_policy = _policy(new_agent)

            def send(origin, question):
                query = question["query"]
                row = {"origin": origin, "height": query["height"],
                       "operation": query.get("operation", question["service"])}
                started = monotonic()
                try:
                    response = loopback_lookup(addresses[origin], question)
                except (OSError, ValueError):
                    attempts.append(row | {"status": "unavailable"})
                    raise
                attempts.append(row | {"status": "complete"})
                traffic.append(row | {"request_bytes": response["requestBytes"],
                                      "response_bytes": response["responseBytes"],
                                      "elapsed_ms": round(1000 * (monotonic() - started), 3)})
                return response

            def hints(question):
                result = send(MIRROR, question)
                return {"type": "output-list", "outputs": [
                    {"context": list(json.dumps(output["context"]).encode())} for output in result["outputs"]
                ]}

            def resolver(label, chain):
                return YnsClient(wasm, send=send, allowed_origins=ORIGINS, ns_cache=NSCache(),
                                 watermarks=SnapshotWatermarks(work / f"{label}.sqlite"),
                                 cache_policy=CachePolicy(30, 5, 30), overlay_lookup=hints,
                                 online_policy=approved_policy(chain))

            client = None

            def apply_view(origin, config, *, start=False, beef=None):
                directory = directories[origin]
                config_directory = (directory / "provider.json").resolve().parent
                provider = config | {"store": os.path.relpath(directory / "signed-zone.sqlite", config_directory)}
                service = SignedOverlayBackend(provider, config_directory)
                if start:
                    processes[origin], addresses[origin] = _host(stack, directory, provider)
                else:
                    _reload(processes[origin], directory, provider, status="view_activated", target=service.authority.target)
                vout = service.authority.context["outpoint"]["vout"]
                submission = config["route"]["child"]["beef"] if beef is None else beef
                self.assertEqual(_submit(addresses[origin], submission)["outputsToAdmit"], [vout])
                providers[origin], configs[origin] = service, provider

            def before_transfer(snapshot, config):
                nonlocal client
                client = resolver("transition", config["chain_config"])
                for origin in ORIGINS:
                    apply_view(origin, config, start=True)
                phases["pids"] = {origin: process.pid for origin, process in processes.items()}
                old_head = providers[OLD].authority
                self.assertEqual(old_head.owner_hash160, snapshot["child_auction"]["winner_hash160"])
                first = _archive(wasm, signer, old_head, old_owner, old_agent, "192.0.2.57", publication_id="01" * 16)
                standby = SnapshotSigner(signer_path)
                retry = _archive(wasm, standby, old_head, old_owner, old_agent, "192.0.2.57",
                                 publication_id="01" * 16, cert=json.loads(first)["authorization"])
                self.assertEqual(retry, first)
                second = _archive(wasm, standby, old_head, old_owner, old_agent, "192.0.2.58", publication_id="02" * 16)
                for origin, archive in ((OLD, first), (NEW, second)):
                    self.assertEqual(providers[origin].run("import", {"archive": b64encode(archive).decode()})["status"],
                                     "accepted")
                self.assertEqual(providers[MIRROR].run("inventory", {})["status"], "evidence_unavailable")
                initial_sync = reconcile(providers[MIRROR], send, NEW)
                self.assertEqual((initial_sync["status"], initial_sync["sequence"]), ("accepted", 2))
                old_route = send(MIRROR, _question(old_head, "route"))["outputs"][0]["context"]
                old_packet = send(MIRROR, _question(old_head, "record", **QUERY))["outputs"][0]["context"]["packet"]
                old_proof = make_evidence(old_route["route"], old_packet, index_proof=old_route["index_proof"])
                historical = verify_historical_evidence(config["chain_config"], old_proof, apex=DOMAIN, **QUERY, **NOW)
                self.assertEqual((historical["sequence"], historical["value"]), (2, "192.0.2.58"))
                got_old = client.resolve(QUERY | {"compare_sources": True}, chain_config=config["chain_config"])
                self.assertEqual((got_old["sequence"], got_old["value"]), (2, "192.0.2.58"))
                self.assertEqual(client.resolve(QUERY, chain_config=config["chain_config"])["ns_source"], "cache")
                # A failed local reload leaves the already verified generation serving.
                rejected = configs[NEW] | {"store": "wrong-store.sqlite"}
                _reload(processes[NEW], directories[NEW], rejected, status="view_rejected", target=old_head.target)
                kept = send(NEW, _question(old_head, "record", **QUERY))["outputs"][0]["context"]["packet"]
                self.assertEqual(kept, old_packet)
                reversed_time = configs[NEW] | {"time_low": NOW["time_high"] + 1}
                _reload(processes[NEW], directories[NEW], reversed_time, status="view_rejected", target=old_head.target)
                kept = send(NEW, _question(old_head, "record", **QUERY))["outputs"][0]["context"]["packet"]
                self.assertEqual(kept, old_packet)
                phases.update(old_head=old_head, old_proof=old_proof, old_route=old_route, old_packet=old_packet,
                              second_archive=second, initial_sync=initial_sync, before=got_old)

            def after_transfer(snapshot, config, observed_ns):
                old_head = phases["old_head"]
                beef = _atomic_successor(configs[NEW]["route"]["child"], config["route"]["child"])
                self.assertEqual(_submit(addresses[NEW], beef)["outputsToAdmit"], [])
                kept = send(NEW, _question(old_head, "record", **QUERY))["outputs"][0]["context"]["packet"]
                self.assertEqual(kept, phases["old_packet"])

                # The symlinked configuration's relative archive store still
                # refers to the same SQLite file from the target directory.
                new_directory = directories[NEW]
                approved = new_directory / "approved"
                approved.mkdir()
                config_path = new_directory / "provider.json"
                config_path.rename(approved / config_path.name)
                config_path.symlink_to(Path(approved.name) / config_path.name)
                apply_view(NEW, config, beef=beef)
                apply_view(MIRROR, config)
                head = providers[NEW].authority
                current = send(NEW, _question(head, "route"))["outputs"]
                self.assertEqual([(item["txid"], item["outputIndex"]) for item in current],
                                 [(head.context["outpoint"]["txid"], head.context["outpoint"]["vout"])])
                self.assertEqual((head.policy_value, head.parent_outpoint, head.zone_root),
                                 (old_head.policy_value, old_head.parent_outpoint, old_head.zone_root))
                self.assertNotEqual(head.owner_hash160, old_head.owner_hash160)
                self.assertEqual(send(NEW, _question(old_head, "route"))["outputs"], [])
                with self.assertRaisesRegex(ValueError, "authenticated holder"):
                    verify_historical_evidence(config["chain_config"], make_evidence(config["route"], phases["old_packet"]),
                                               apex=DOMAIN, **QUERY, **NOW)
                gap_start = len(traffic)
                client._online_policy.approve(view_binding(config["chain_config"]))
                self.assertEqual(client.resolve(QUERY, chain_config=config["chain_config"])["status"],
                                 "evidence_unavailable")
                phases.update(transferred=head, transfer_blocks=snapshot["child"]["blocks"],
                              transfer_observed_ns=observed_ns, transfer_gap_traffic=traffic[gap_start:])

            def stage_update(outpoint):
                head = phases["transferred"]
                staged = _archive(wasm, SnapshotSigner(signer_path), head, new_owner, new_agent,
                                  "192.0.2.59", publication_id="03" * 16, outpoint=outpoint, policy=next_policy)
                self.assertEqual(json.loads(staged)["snapshot"]["body"]["sequence"], 1)
                save_atomic(work / "staged-zone.json", staged)
                with self.assertRaises(ValueError):
                    providers[NEW].run("import", {"archive": b64encode(staged).decode()})
                self.assertEqual(providers[NEW].run("inventory", {})["status"], "evidence_unavailable")
                phases.update(staged_outpoint=outpoint, staged_ns=monotonic_ns())

            def after_update(snapshot, config, observed_ns):
                self.assertLess(phases["staged_ns"], observed_ns)
                for origin in (NEW, MIRROR):
                    apply_view(origin, config)
                    self.assertEqual(providers[origin].run("inventory", {})["status"], "evidence_unavailable")
                self.assertEqual({origin: process.pid for origin, process in processes.items()}, phases["pids"])
                head = providers[NEW].authority
                transfer = phases["transferred"]
                self.assertEqual(head.context["outpoint"], phases["staged_outpoint"])
                self.assertEqual((head.owner_hash160, head.parent_outpoint, head.policy_value),
                                 (transfer.owner_hash160, transfer.parent_outpoint, next_policy))
                self.assertNotEqual(head.zone_root, transfer.zone_root)
                self.assertEqual(send(OLD, _question(head, "route"))["outputs"], [])
                approval = config["chain_config"]
                verify_kwargs = {"apex": DOMAIN, **QUERY, **NOW}
                with self.assertRaisesRegex(ValueError, "coverage must include every block"):
                    verify_historical_evidence(approval, phases["old_proof"], **verify_kwargs)
                stale_child = phases["old_route"]["route"]["child"]
                successor_blocks = phases["transfer_blocks"] + snapshot["child"]["blocks"]
                stale_route = config["route"] | {"child": stale_child | {"blocks": stale_child["blocks"] + successor_blocks}}
                with self.assertRaisesRegex(ValueError, "Lease is spent"):
                    verify_historical_evidence(approval, make_evidence(stale_route, phases["old_packet"]), **verify_kwargs)
                with self.assertRaisesRegex(ValueError, "authenticated holder"):
                    providers[MIRROR].run("import", {"archive": b64encode(phases["second_archive"]).decode()})

                staged = (work / "staged-zone.json").read_bytes()
                import_request = {"archive": b64encode(staged).decode()}
                issued = providers[NEW].run("import", import_request)
                self.assertEqual(issued["status"], "accepted")
                repair_start = len(traffic)
                recovery = reconcile(providers[MIRROR], send, NEW)
                repair_traffic = traffic[repair_start:]
                self.assertEqual((recovery["status"], recovery["sequence"]), ("accepted", 1))
                reference = providers[MIRROR].run("inventory", {})["reference"]
                self.assertEqual(json_bytes(reference), json_bytes(issued["reference"]))
                refresh_start = len(traffic)
                client._online_policy.approve(view_binding(approval))
                refreshed = client.resolve(QUERY, chain_config=approval)
                first_verified_ns = monotonic_ns()
                refresh_traffic = traffic[refresh_start:]
                self.assertEqual((refreshed["sequence"], refreshed["value"], refreshed["control_outpoint"]),
                                 (1, "192.0.2.59", head.control_outpoint))

                # Restart only after exercising the live switch and persist both stores.
                for process in processes.values():
                    _stop(process)
                processes[MIRROR], addresses[MIRROR] = _host(stack, directories[MIRROR], configs[MIRROR], resume=True)
                reloaded = SignedOverlayBackend(configs[MIRROR], directories[MIRROR])
                repeat = reloaded.run("import", import_request | {"reference": reference})
                self.assertEqual(repeat["status"], "duplicate")
                self.assertEqual(json_bytes(repeat["reference"]), json_bytes(reference))

                cold_attempt = len(attempts)
                cold_start = len(traffic)
                cold_client = resolver("cold", approval)
                cold = cold_client.resolve(QUERY, chain_config=approval)
                self.assertEqual((cold["sequence"], cold["value"], cold["control_outpoint"]),
                                 (1, "192.0.2.59", head.control_outpoint))
                cold_traffic = traffic[cold_start:]
                cold_attempts = attempts[cold_attempt:]
                self.assertEqual([row["operation"] for row in cold_traffic], ["route", "ls_yns_index", "record"])
                self.assertTrue(all(row["origin"] == MIRROR for row in cold_traffic))
                self.assertEqual(cold_client.resolve(QUERY, chain_config=approval)["ns_source"], "cache")
                self.assertEqual(len(attempts), cold_attempt + len(cold_attempts))
                phases["result"] = {
                    "status": "pass", "auction": snapshot["child_auction"], "before": phases["before"],
                    "after": cold, "initial_sync": phases["initial_sync"], "recovery": recovery, "duplicate": repeat,
                    "hot_switch_pids": phases["pids"], "mirror_restarted_pid": processes[MIRROR].pid,
                    "transfer_to_verified_ms": round((first_verified_ns - phases["transfer_observed_ns"]) / 1e6, 3),
                    "policy_update_to_verified_ms": round((first_verified_ns - observed_ns) / 1e6, 3),
                    "transfer_gap_traffic": phases["transfer_gap_traffic"], "repair_traffic": repair_traffic,
                    "refresh_traffic": refresh_traffic, "cold_traffic": cold_traffic, "cold_attempts": cold_attempts,
                    "approved_view_bytes": len(json_bytes(approval["view"])),
                }

            def observe(phase, snapshot, observed_ns):
                config = _provider_config(snapshot, snapshot, checkout, wasm)
                if phase == "before_child_transfer":
                    before_transfer(snapshot, config)
                elif phase == "after_child_transfer":
                    after_transfer(snapshot, config, observed_ns)
                elif phase == "after_child_policy_update":
                    after_update(snapshot, config, observed_ns)
                else:
                    self.fail(f"unexpected confirmation phase: {phase}")

            history = run(checkout, binary, node, child_policy=_policy(old_agent), child_successor_policy=next_policy,
                          child_index=format_ynsindex([OLD, NEW]), child_bid=True, on_view=observe,
                          before_child_update=stage_update)
            self.assertEqual((history["height"], history["after_child_transfer"]["height"],
                              history["after_child_policy_update"]["height"]), (114, 115, 116))
            report = os.getenv("YNS_SIGNED_OVERLAY_TRANSFER_REPORT")
            if report:
                with Path(report).open("x", encoding="utf-8") as output:
                    output.write(json.dumps(phases["result"], indent=2) + "\n")


if __name__ == "__main__":
    unittest.main()
