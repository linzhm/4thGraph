"""Exercise the four role HTTP API with direct signed delegation and three Overlays."""

from contextlib import ExitStack, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
from urllib.request import Request, urlopen
import unittest

from test_bsv_direct_online_regtest import _view_prefix
from test_bsv_signed_direct_delegation_regtest import APEX, ENV, QUERY, RUNNER
from test_bsv_signed_overlay_regtest import MIRROR, NEW, OLD, _host, _key, _stop, _submit
from test_bsv_signed_overlay_transfer_regtest import _reload
from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES, direct_signed_authority, direct_verify
from bsv_offchain_resolution import prove_record, sign_records
from bsv_signed_overlay_client import loopback_lookup
from role_demo_backend import SCHEMA, RoleDemo, load_config, serve
from yns_offchain_wire import compressed_public_key, public_key_hash160, sign_authorization


@contextmanager
def role_http(demo):
    server = serve(demo, 0)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def action(address, role, operation, **fields):
    request = Request(address + "/api/action", data=json.dumps({"role": role, "action": operation, **fields}).encode(),
                      headers={"Content-Type": "application/json", "Origin": address})
    with urlopen(request, timeout=90) as response:
        return json.load(response)


@unittest.skipUnless(all(os.getenv(name) for name in ENV),
                     "requires signed-child node export, approved view and WASM, and pinned Overlay package")
class DirectRoleDemoRegtest(unittest.TestCase):
    def test_four_roles_use_verified_direct_delegation_through_outage_and_transfer(self):
        directory, digest, checkout, manifest, manifest_digest, _ = map(os.environ.__getitem__, ENV)
        fixture = Path(directory)
        raw_view = (fixture / "view.json").read_bytes()
        self.assertEqual(sha256(raw_view).hexdigest(), digest)
        view = json.loads(raw_view)
        wasm = SimpleNamespace(manifest=Path(manifest), manifest_sha256=manifest_digest)

        def chain(phase):
            return {"profile": DIRECT_PROFILE, "chain": view["genesis"], "rules": DIRECT_RULES,
                    "root_outpoint": view["root_outpoint"], "view": _view_prefix(view, phase)}

        with TemporaryDirectory(prefix="yns-direct-role-") as directory, ExitStack() as stack:
            work = Path(directory)
            payloads, admissions = {}, {}
            for phase in ("current", "child_transfer"):
                admission = work / f"{phase}.beef"
                packed = subprocess.run(
                    [sys.executable, str(RUNNER), "pack", "--phase", phase, "--checkout", checkout,
                     "--evidence", str(fixture / "evidence.json"), "--approved-view", str(fixture / "view.json"),
                     "--view-sha256", digest, "--admission-out", str(admission)],
                    check=True, capture_output=True, timeout=90,
                )
                payloads[phase], admissions[phase] = json.loads(packed.stdout), admission

            def authority(phase, owner):
                result = direct_verify(wasm, chain(phase) | {"fourthgraph": checkout}, QUERY["name"], QUERY["kind"],
                                       payloads[phase])
                self.assertEqual(result["status"], "signed")
                proven = direct_signed_authority(result)
                self.assertEqual(proven.owner_hash160, public_key_hash160(compressed_public_key(owner)))
                return proven

            owner, successor, publisher = _key(12), _key(13), _key(14)
            before, after = authority("current", owner), authority("child_transfer", successor)
            self.assertNotEqual(before.control_outpoint, after.control_outpoint)
            self.assertEqual(before.round_id, after.round_id)

            def packet(proven, holder, sequence, value):
                authorization = sign_authorization(proven.policy_value, proven.context, holder)
                records = [{"key": {"relative": "api", "kind": "A"}, "value": value}]
                snapshot = sign_records(wasm, APEX, proven.policy_value, authorization, records,
                                        sequence=sequence, not_before=1001, not_after=1020, ttl=15, agent_key=publisher)
                return {"authorization": authorization, "snapshot": snapshot,
                        "proof": prove_record(wasm, APEX, QUERY["name"], QUERY["kind"], records)}

            first = packet(before, owner, 1, "192.0.2.48")
            newer = packet(before, owner, 2, "192.0.2.49")

            def overlay_config(phase, signed):
                return chain(phase) | {"domain": "mo", **QUERY, "payload": payloads[phase], "signed_record": signed}

            provider_dirs = {OLD: work / "primary", NEW: work / "backup", MIRROR: work / "mirror"}
            overlays = {origin: _host(stack, path, overlay_config("current", first if origin == OLD else newer))
                        for origin, path in provider_dirs.items()}
            providers = {origin: endpoint for origin, (_, endpoint) in overlays.items()}
            for endpoint in providers.values():
                receipt = _submit(endpoint, admissions["current"].read_bytes().hex())
                self.assertEqual(receipt["outputsToAdmit"], [0])

            watermark_dir = work / "watermarks"
            watermark_dir.mkdir()
            traffic = []
            wrong_subject = False

            def transport(endpoint, question):
                operation = question["query"]["operation"]
                traffic.append((endpoint, operation))
                reply = loopback_lookup(endpoint, question)
                if wrong_subject and operation == "route":
                    output, = reply["outputs"]
                    return reply | {"outputs": [output | {"txid": view["root_outpoint"]["txid"]}]}
                return reply

            def demo(phase, origins, state_dir=watermark_dir):
                config = {"schema": SCHEMA, "chain_config": chain(phase) | {
                    "fourthgraph": checkout, "manifest": manifest, "manifest_sha256": manifest_digest,
                }, "providers": origins, "time_low": 1004, "time_high": 1004, **QUERY,
                    "watermark_dir": str(state_dir)}
                raw = json.dumps(config).encode()
                path = work / f"demo-{phase}.json"
                path.write_bytes(raw)
                return RoleDemo(load_config(path, sha256(raw).hexdigest()), transport=transport)

            with role_http(demo("current", providers)) as address:
                with urlopen(address + "/api/state", timeout=10) as response:
                    state = json.load(response)
                self.assertEqual(state["mode"], "local_direct_regtest")
                self.assertEqual(state["default_query"], QUERY)
                self.assertEqual((state["view"]["target"], state["view"]["height"]), (before.target, before.height))
                self.assertEqual(state["view"]["root_outpoint"], view["root_outpoint"])
                self.assertEqual(state["capabilities"], {"visitor": ["resolve"], "holder": ["inspect"],
                                                        "root": ["verify"], "server": ["inspect"]})
                self.assertEqual(state["provider_endpoints"], providers)

                traffic.clear()
                root = action(address, "root", "verify", provider=MIRROR)
                self.assertEqual((root["status"], root["provider"], root["root_outpoint"], root["target"], root["height"]),
                                 ("verified", MIRROR, view["root_outpoint"], before.target, before.height))
                parent = root["parent_outpoint"]
                self.assertEqual(f"{parent['txid']}:{parent['vout']}", before.parent_outpoint)
                self.assertGreater(root["route_response_bytes"], 0)
                self.assertEqual(traffic, [(providers[MIRROR], "route")])
                traffic.clear()
                holder = action(address, "holder", "inspect", provider=NEW)
                self.assertEqual((holder["status"], holder["provider"], holder["domain"], holder["control_outpoint"],
                                  holder["owner_hash160"], holder["zone_root"], holder["effective_expiry_height"],
                                  holder["target"], holder["height"], holder["zone_mode"]),
                                 ("verified", NEW, APEX, before.control_outpoint, before.owner_hash160, before.zone_root,
                                  before.effective_expiry_height, before.target, before.height, "signed"))
                self.assertEqual(traffic, [(providers[NEW], "route")])

                traffic.clear()
                server = action(address, "server", "inspect", provider=OLD)
                self.assertEqual((server["status"], server["provider"]), ("verified", OLD))
                self.assertGreater(server["route_response_bytes"], 0)
                self.assertEqual((server["answer"]["status"], server["answer"]["value"], server["answer"]["sequence"],
                                  server["answer"]["control_outpoint"]),
                                 ("record", "192.0.2.48", 1, before.control_outpoint))
                self.assertEqual(traffic, [(providers[OLD], "route"), (providers[OLD], "record")])

                traffic.clear()
                first = action(address, "visitor", "resolve")
                self.assertEqual((first["status"], first["value"], first["sequence"]), ("record", "192.0.2.48", 1))
                self.assertEqual(traffic, [(providers[OLD], "route"), (providers[OLD], "record")])
                traffic.clear()
                warm = action(address, "visitor", "resolve")
                self.assertEqual((warm["value"], warm["ns_source"]), (first["value"], "cache"))
                self.assertEqual(traffic, [])

                traffic.clear()
                compared = action(address, "visitor", "resolve", compare_sources=True)
                self.assertEqual((compared["status"], compared["value"], compared["sequence"],
                                  compared["control_outpoint"], compared["target"], compared["height"]),
                                 ("record", "192.0.2.49", 2, before.control_outpoint, before.target, before.height))
                self.assertEqual({endpoint for endpoint, operation in traffic if operation == "record"},
                                 set(providers.values()))

                wrong_subject = True
                try:
                    invalid_root = action(address, "root", "verify", provider=MIRROR)
                    invalid_holder = action(address, "holder", "inspect", provider=MIRROR)
                    self.assertEqual(invalid_root["status"], "evidence_unavailable")
                    self.assertEqual(invalid_holder["status"], "evidence_unavailable")
                    self.assertNotIn("root_outpoint", invalid_root)
                    self.assertNotIn("control_outpoint", invalid_holder)
                finally:
                    wrong_subject = False

                _stop(overlays[OLD][0])
                _stop(overlays[NEW][0])
                self.assertIsNotNone(overlays[OLD][0].poll())
                self.assertIsNotNone(overlays[NEW][0].poll())
                recovered = action(address, "visitor", "resolve", compare_sources=True, refresh=True)
                self.assertEqual((recovered["status"], recovered["value"], recovered["target"]),
                                 ("record", "192.0.2.49", before.target))
                self.assertTrue(any(row["origin"] == MIRROR and row["status"] == "verified"
                                    for row in recovered["sources"]))

            cold_state = work / "cold-watermarks"
            cold_state.mkdir()
            with role_http(demo("current", providers, cold_state)) as address:
                traffic.clear()
                cold_recovery = action(address, "visitor", "resolve")
                self.assertEqual((cold_recovery["status"], cold_recovery["value"], cold_recovery["target"]),
                                 ("record", "192.0.2.49", before.target))
                self.assertEqual([operation for endpoint, operation in traffic if endpoint == providers[MIRROR]],
                                 ["route", "record"])

            mirror_process, mirror_endpoint = overlays[MIRROR]
            moved_view = "child_transfer"

            def reload_mirror(signed):
                _reload(mirror_process, provider_dirs[MIRROR], overlay_config(moved_view, signed),
                        status="view_activated", target=after.target)

            reload_mirror(newer)
            admitted = _submit(mirror_endpoint, admissions[moved_view].read_bytes().hex())
            self.assertEqual(admitted["outputsToAdmit"], [0])
            with role_http(demo(moved_view, {MIRROR: mirror_endpoint})) as address:
                holder = action(address, "holder", "inspect", provider=MIRROR)
                self.assertEqual((holder["status"], holder["control_outpoint"], holder["owner_hash160"], holder["target"]),
                                 ("verified", after.control_outpoint, after.owner_hash160, after.target))
                server = action(address, "server", "inspect", provider=MIRROR)
                self.assertEqual(server["status"], "evidence_unavailable")
                self.assertNotIn("value", server.get("answer", {}))
                refused = action(address, "visitor", "resolve")
                self.assertEqual((refused["status"], refused["target"]), ("evidence_unavailable", after.target))
                self.assertNotIn("value", refused)

                reload_mirror(packet(after, successor, 1, "192.0.2.50"))
                accepted = action(address, "visitor", "resolve", refresh=True)
                self.assertEqual((accepted["status"], accepted["value"], accepted["sequence"],
                                  accepted["control_outpoint"], accepted["target"], accepted["height"]),
                                 ("record", "192.0.2.50", 1, after.control_outpoint, after.target, after.height))


if __name__ == "__main__":
    unittest.main()
