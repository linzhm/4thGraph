"""Recover a missed Lease update through the running official BRC-24 host."""

from contextlib import ExitStack, closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_bsv_direct_online_regtest import _view_prefix
from test_bsv_signed_direct_delegation_regtest import APEX, ENV, QUERY, RUNNER
from test_bsv_signed_overlay_regtest import MIRROR, NEW, OLD, _host, _key, _stop, _submit, approved_policy
from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES
from bsv_mosaic_yns_client import YnsClient
from bsv_offchain_resolution import sign_records
from bsv_signed_overlay_backend import SignedOverlayBackend
from bsv_signed_overlay_client import SERVICE, loopback_lookup
from bsv_signed_zone_discovery import NSCache
from bsv_zone_io import json_bytes, save_atomic
from yns_cache import CachePolicy
from yns_offchain_watermark import SnapshotWatermarks
from yns_offchain_wire import sign_authorization


ALTERNATE = ("YNS_PEER_EVENT_ALTERNATE_DIR", "YNS_PEER_EVENT_ALTERNATE_VIEW_SHA256")
DRIVER = Path(__file__).resolve().parents[1] / "fourthgraph/namespace/bsv_direct_overlay_recovery.py"


def _approved_export(directory, digest):
    raw = (directory / "view.json").read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("fixture view differs from its independently approved digest")
    return json.loads(raw)


def _chain(view, phase):
    return {"profile": DIRECT_PROFILE, "chain": view["genesis"], "rules": DIRECT_RULES,
            "root_outpoint": view["root_outpoint"], "view": _view_prefix(view, phase)}


def _route_question(view):
    return {"service": SERVICE, "query": {
        "domain": "mo", "authority_profile": DIRECT_PROFILE, "operation": "route",
        "target": view["target"], "height": view["height"], **QUERY,
    }}


def _applied_anchor(database, outpoint):
    with closing(sqlite3.connect(database)) as connection:
        return connection.execute(
            "SELECT proven, blockHeight, blockHash FROM applied_transactions WHERE txid = ? AND topic = ?",
            (outpoint.split(":", 1)[0], "tm_yns_lease_v1"),
        ).fetchone()


def _wait_event(process, log, stderr, *, status, target, offset=0):
    deadline = monotonic() + 30
    while process.poll() is None and monotonic() < deadline:
        lines = log.read_bytes()[offset:].split(b"\n")[:-1]
        for line in lines:
            if not line.startswith(b"{"):
                continue
            event = json.loads(line)
            if (event.get("status"), event.get("target")) == (status, target):
                return event
        sleep(0.05)
    raise RuntimeError(f"did not receive {status} for {target}\n"
                       f"{log.read_text(errors='replace')[-4000:]}\n{stderr.read_text(errors='replace')[-4000:]}")


@unittest.skipUnless(all(os.getenv(name) for name in (*ENV, *ALTERNATE)),
                     "requires both approved regtest exports and pinned WASM and Overlay dependencies")
class DirectOverlayRecoveryRegtest(unittest.TestCase):
    def test_missed_update_recovers_from_third_running_overlay(self):
        from bsv_direct_overlay_recovery import recover_direct_overlay

        directory, digest, checkout, manifest, manifest_digest, _ = map(os.environ.__getitem__, ENV)
        fixture = Path(directory)
        view = _approved_export(fixture, digest)
        alternate_fixture = Path(os.environ[ALTERNATE[0]])
        alternate_digest = os.environ[ALTERNATE[1]]
        alternate = _approved_export(alternate_fixture, alternate_digest)
        wasm = SimpleNamespace(manifest=Path(manifest), manifest_sha256=manifest_digest)

        old = _chain(view, "current")
        new = _chain(view, "child_transfer")
        foreign = _chain(alternate, "child_transfer")
        self.assertEqual(new["view"]["height"], foreign["view"]["height"])
        self.assertNotEqual(new["view"]["target"], foreign["view"]["target"])

        with TemporaryDirectory(prefix="yns-verified-overlay-recovery-") as name, ExitStack() as stack:
            work = Path(name)

            def provider(source, source_digest, chain, phase, role):
                admission = work / f"{role}.beef"
                result = subprocess.run(
                    [sys.executable, str(RUNNER), "pack", "--phase", phase, "--checkout", checkout,
                     "--evidence", str(source / "evidence.json"), "--approved-view", str(source / "view.json"),
                     "--view-sha256", source_digest, "--admission-out", str(admission)],
                    check=True, capture_output=True, timeout=90)
                config = chain | {"domain": "mo", **QUERY, "payload": json.loads(result.stdout),
                    "zone_store": {"fourthgraph": checkout, "manifest": manifest, "manifest_sha256": manifest_digest,
                                   "store": "signed-zone.sqlite", "time_low": 1004, "time_high": 1004}}
                return config, admission.read_bytes().hex()

            def import_zone(config, path, owner, value, *, sequence=1):
                backend = SignedOverlayBackend(config, path)
                auth = backend.authority
                authorization = sign_authorization(auth.policy_value, auth.context, _key(owner))
                records = [{"key": {"relative": "api", "kind": "A"}, "value": value}]
                snapshot = sign_records(wasm, APEX, auth.policy_value, authorization, records,
                                        sequence=sequence, not_before=1001, not_after=1020, ttl=15, agent_key=_key(14))
                result = backend.run("import", {"archive": {"authorization": authorization,
                    "snapshot": snapshot, "records": records}})
                self.assertEqual(result["status"], "accepted")
                return auth

            def cold(endpoint, chain):
                with TemporaryDirectory(dir=work, prefix="cold-") as cold_path:
                    client = YnsClient(wasm, send=lambda _, question: loopback_lookup(endpoint, question),
                                       allowed_origins=[OLD], ns_cache=NSCache(),
                                       watermarks=SnapshotWatermarks(Path(cold_path) / "resolver.sqlite"),
                                       cache_policy=CachePolicy(30, 5, 30), online_policy=approved_policy(chain))
                    return client.resolve(QUERY, chain_config=chain | {"fourthgraph": checkout})

            recipient, wrong, source = (work / role for role in ("recipient", "other-branch", "source"))
            stage = work / "recipient.stage.json"
            approval = work / "recipient.approved-view.json"
            save_atomic(approval, json_bytes(old["view"]))
            recovery_env = {"YNS_OVERLAY_RECOVERY_STAGE": str(stage), "YNS_OVERLAY_RECOVERY_VIEW": str(approval)}

            # The receiver starts with only its previous route. Only the two
            # source processes are provisioned with H126 BEEF.
            recipient_config, admission = provider(fixture, digest, old, "current", "recipient")
            with patch.dict(os.environ, recovery_env):
                receiver, address = _host(stack, recipient, recipient_config)
            self.assertEqual(_submit(address, admission)["outputsToAdmit"], [0])
            previous = import_zone(recipient_config, recipient, 12, "192.0.2.81")
            self.assertEqual(cold(address, old)["value"], "192.0.2.81")

            wrong_config, admission = provider(alternate_fixture, alternate_digest, foreign, "child_transfer", "wrong")
            wrong_process, wrong_address = _host(stack, wrong, wrong_config)
            self.assertEqual(_submit(wrong_address, admission)["outputsToAdmit"], [0])
            wrong_reply = loopback_lookup(wrong_address, _route_question(foreign["view"]))
            self.assertEqual(len(wrong_reply["outputs"]), 1)

            source_config, admission = provider(fixture, digest, new, "child_transfer", "source")
            source_process, source_address = _host(stack, source, source_config)
            self.assertEqual(_submit(source_address, admission)["outputsToAdmit"], [0])
            endpoints = {NEW: wrong_address, MIRROR: source_address}

            save_atomic(approval, json_bytes(new["view"]))
            config_path = recipient / "provider.json"
            baseline = config_path.read_bytes()
            self.assertEqual(loopback_lookup(address, _route_question(old["view"]))["outputs"], [])
            self.assertEqual(loopback_lookup(address, _route_question(new["view"]))["outputs"], [])

            def replay_foreign(_, question):
                self.assertEqual(question["query"]["operation"], "route")
                self.assertEqual(question["query"]["target"], new["view"]["target"])
                return wrong_reply

            rejected = recover_direct_overlay(config_path, stage, new["view"],
                                              send=replay_foreign, origins=(NEW,))
            self.assertEqual(rejected["status"], "evidence_unavailable")
            self.assertFalse(stage.exists())
            self.assertEqual(config_path.read_bytes(), baseline)
            _stop(wrong_process)

            sources = work / "sources.json"
            save_atomic(sources, json_bytes(endpoints))
            driver_log, driver_error = work / "recovery.stdout", work / "recovery.stderr"
            driver = subprocess.Popen(
                [sys.executable, str(DRIVER), str(config_path), str(stage), str(approval), str(sources),
                 "--interval", "0.5"], stdout=stack.enter_context(driver_log.open("wb")),
                stderr=stack.enter_context(driver_error.open("wb")),
            )
            stack.callback(_stop, driver)
            target = new["view"]["target"]
            missing = _wait_event(driver, driver_log, driver_error, status="evidence_unavailable", target=target)
            self.assertEqual(missing["route"]["origin"], MIRROR)
            self.assertCountEqual([(item["origin"], item["operation"]) for item in missing["attempts"]],
                                  [(NEW, "route"), (NEW, "archive"), (MIRROR, "archive")])
            self.assertFalse(stage.exists())
            self.assertEqual(config_path.read_bytes(), baseline)
            self.assertEqual(loopback_lookup(address, _route_question(new["view"]))["outputs"], [])

            # There is no notification or direct submit to the receiver.
            # The same resident driver retries the missing archive and the
            # running host watches for the candidate and activates it.
            host_log, host_error = recipient / "host.stdout", recipient / "host.stderr"
            offset = host_log.stat().st_size
            authority = import_zone(source_config, source, 13, "192.0.2.82")
            self.assertNotEqual(previous.control_outpoint, authority.control_outpoint)
            prepared = _wait_event(driver, driver_log, driver_error, status="staged", target=target)
            self.assertEqual((prepared["route"]["origin"], prepared["archive"]["origin"], prepared["sequence"]),
                             (MIRROR, MIRROR, 1))
            for field in ("inventory_bytes", "archive_bytes"):
                self.assertGreater(prepared["archive"][field], 0)
            _wait_event(receiver, host_log, host_error, status="view_activated", target=target, offset=offset)
            persisted = json.loads(config_path.read_bytes())
            self.assertEqual(persisted["view"], new["view"])
            self.assertEqual(persisted["payload"], source_config["payload"])
            database = recipient / "overlay.sqlite"
            main_anchor = _applied_anchor(database, authority.control_outpoint)
            self.assertEqual(main_anchor, (1, new["view"]["height"], target))
            _stop(source_process)
            _wait_event(driver, driver_log, driver_error, status="already_active", target=target)
            _stop(driver)

            answer = cold(address, new)
            self.assertEqual((answer["status"], answer["value"], answer["control_outpoint"]),
                             ("record", "192.0.2.82", authority.control_outpoint))
            self.assertEqual(loopback_lookup(address, _route_question(old["view"]))["outputs"], [])

            _stop(receiver)
            committed = config_path.read_bytes()
            # Model an incomplete SDK admission using only the recipient's
            # stopped fixture database. Its retained output and archive must
            # suffice to reconstruct the missing applied-transaction row.
            with closing(sqlite3.connect(database)) as connection, connection:
                removed = connection.execute(
                    "DELETE FROM applied_transactions WHERE txid = ? AND topic = ?",
                    (authority.context["outpoint"]["txid"], "tm_yns_lease_v1"),
                )
                self.assertEqual(removed.rowcount, 1)
            self.assertIsNone(_applied_anchor(database, authority.control_outpoint))
            restarted_log, restarted_error = recipient / "restart.stdout", recipient / "restart.stderr"
            restarted_process = subprocess.Popen(
                ["node", str(DRIVER.parent / "overlay/host.mjs"), sys.executable, str(config_path),
                 str(database), address.rsplit(":", 1)[-1]], env=dict(os.environ, **recovery_env),
                stdout=stack.enter_context(restarted_log.open("wb")),
                stderr=stack.enter_context(restarted_error.open("wb")),
            )
            stack.callback(_stop, restarted_process)
            ready = _wait_event(restarted_process, restarted_log, restarted_error, status="ready", target=None)
            restarted = f"http://127.0.0.1:{ready['port']}"
            self.assertEqual(restarted, address)
            deadline = monotonic() + 20
            while _applied_anchor(database, authority.control_outpoint) is None and monotonic() < deadline:
                if restarted_process.poll() is not None:
                    break
                sleep(0.05)
            self.assertEqual(_applied_anchor(database, authority.control_outpoint), main_anchor,
                             restarted_error.read_text(errors="replace")[-4000:])
            self.assertEqual(config_path.read_bytes(), committed)
            answer = cold(restarted, new)
            self.assertEqual((answer["status"], answer["value"], answer["control_outpoint"]),
                             ("record", "192.0.2.82", authority.control_outpoint))

            # The supplied branches confirm the same txid with the same Merkle
            # root in distinct blocks. Activate the other locally approved
            # block with the retained outpoint and a higher signed sequence.
            wrong_process, wrong_address = _host(stack, wrong, wrong_config, resume=True)
            alternate_auth = import_zone(wrong_config, wrong, 13, "192.0.2.83", sequence=2)
            self.assertEqual(alternate_auth.control_outpoint, authority.control_outpoint)
            offset = restarted_log.stat().st_size
            save_atomic(approval, json_bytes(foreign["view"]))
            self.assertEqual(loopback_lookup(restarted, _route_question(new["view"]))["outputs"], [])
            self.assertEqual(loopback_lookup(restarted, _route_question(foreign["view"]))["outputs"], [])
            switched = recover_direct_overlay(config_path, stage, foreign["view"],
                                              send=lambda _, q: loopback_lookup(wrong_address, q), origins=(NEW,))
            self.assertEqual((switched["status"], switched["sequence"]), ("staged", 2))
            _wait_event(restarted_process, restarted_log, restarted_error, status="view_activated",
                        target=foreign["view"]["target"], offset=offset)
            self.assertEqual(json.loads(config_path.read_bytes())["view"], foreign["view"])
            alternate_anchor = _applied_anchor(database, alternate_auth.control_outpoint)
            self.assertEqual(alternate_anchor, (1, foreign["view"]["height"], foreign["view"]["target"]))
            _stop(wrong_process)
            alternate_answer = cold(restarted, foreign)
            self.assertEqual((alternate_answer["status"], alternate_answer["value"], alternate_answer["control_outpoint"]),
                             ("record", "192.0.2.83", alternate_auth.control_outpoint))
            self.assertEqual(loopback_lookup(restarted, _route_question(new["view"]))["outputs"], [])

            if report := os.getenv("YNS_DIRECT_OVERLAY_RECOVERY_REPORT"):
                with Path(report).open("xb") as output:
                    output.write(json_bytes({"recovery": prepared, "restart_answer": answer,
                                             "main_anchor": main_anchor, "switch": switched,
                                             "alternate_answer": alternate_answer, "alternate_anchor": alternate_anchor}))
