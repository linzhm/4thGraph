"""Resolve a static record and its signed successor over the same BRC-24 API."""

from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from test_bsv_signed_overlay_regtest import DOMAIN, NAME, NEW, OLD, REQUIRED, _host, _key, _submit, approved_policy, view_binding
from bsv_mosaic_yns_client import YnsClient
from bsv_offchain_resolution import prove_record, sign_records
from bsv_signed_overlay_backend import SignedOverlayBackend
from bsv_signed_overlay_client import fixed_slot_bootstrap, loopback_lookup
from bsv_signed_zone_discovery import INDEX_KEY, NSCache
from bsv_zone_io import wasm_state as _wasm
from yns_cache import CachePolicy
from yns_offchain_watermark import SnapshotWatermarks
from yns_offchain_wire import compressed_public_key, make_policy, sign_authorization
from yns_online_policy import OnlinePolicyError
from zone_regtest import run


def _config(checkout, wasm, history, snapshot):
    view = {key: snapshot[key] for key in ("checkpoint", "headers", "transaction_counts", "target", "height")}
    chain = {"fourthgraph": str(checkout), "manifest": str(wasm.manifest),
             "manifest_sha256": wasm.manifest_sha256, "view": view, "rules": history["rules"],
             "root_outpoint": history["parent"]["root_outpoint"], "chain": history["chain_id"]}
    route = {role: {key: value for key, value in snapshot[role].items() if key != "records"}
             for role in ("parent", "child")}
    records = snapshot["child"]["records"]
    route["policy"] = _wasm(wasm, "prove_leased_zone", name=DOMAIN, kind="YNSOFFLINE",
                            parent_records=snapshot["parent"]["records"], child_records=records)
    index = _wasm(wasm, "prove_zone_record", records=records, key=INDEX_KEY)
    return {"chain_config": chain, "route": route, "index_proof": index, "store": "provider.sqlite",
            "zone_records": records, "time_low": 1004, "time_high": 1004}


@unittest.skipUnless(os.getenv("YNS_OVERLAY_PACKAGE_DIR") and all(os.getenv(k) for k in REQUIRED),
                     "provide the Overlay package, regtest paths and local namespace pair/Lease manifest approvals")
class UnifiedOverlayRegtest(unittest.TestCase):
    def test_policy_proof_controls_record_mode_and_cache(self):
        checkout, binary, manifest = (Path(os.environ[name]).resolve() for name in REQUIRED[:3])
        pin = os.environ[REQUIRED[3]]
        self.assertEqual(sha256(manifest.read_bytes()).hexdigest(), pin)
        wasm = SimpleNamespace(manifest=manifest, manifest_sha256=pin)
        agent = _key(34)
        policy = make_policy(agent_pubkey=compressed_public_key(agent), not_before=1000,
                             policy_not_after=1050, max_record_lifetime=30, max_advertised_ttl=20, record_types=["A"])
        with TemporaryDirectory(prefix="yns-unified-overlay-") as directory, ExitStack() as stack:
            work = Path(directory)
            node = work / "node"
            node.mkdir()
            history = run(checkout, binary, node, child_successor_policy=policy, child_static_a="192.0.2.56",
                          child_bid=True)
            configs = {OLD: _config(checkout, wasm, history, history),
                       NEW: _config(checkout, wasm, history, history["after_child_policy_update"])}
            addresses = {}
            for origin, label in ((OLD, "old"), (NEW, "new")):
                _, addresses[origin] = _host(stack, work / label, configs[origin])
                outpoint = configs[origin]["route"]["child"]["lease_outpoint"]
                admitted = _submit(addresses[origin], configs[origin]["route"]["child"]["beef"])
                self.assertEqual(admitted["outputsToAdmit"], [outpoint["vout"]])

            route_wire = {}
            for origin, stage in ((OLD, "onchain"), (NEW, "signed")):
                view = configs[origin]["chain_config"]["view"]
                route_query = {"service": "ls_yns_signed_zone_v1", "query": {
                    "operation": "route", "domain": DOMAIN, "target": view["target"], "height": view["height"],
                }}
                identity = loopback_lookup(addresses[origin], route_query, compact_route=False)
                compact = loopback_lookup(addresses[origin], route_query)
                self.assertEqual(len(compact["outputs"]), 1)
                self.assertEqual(compact["outputs"], identity["outputs"])
                self.assertLess(compact["responseBytes"], identity["responseBytes"])
                route_wire[stage] = {encoding: {"request_body_bytes": result["requestBytes"],
                    "response_body_bytes": result["responseBytes"]}
                    for encoding, result in (("identity", identity), ("compact", compact))}

            traffic = []

            def send(origin, question):
                reply = loopback_lookup(addresses[origin], question)
                traffic.append(reply["responseBytes"])
                return reply

            ns_cache = NSCache()
            old, _, _ = fixed_slot_bootstrap(configs[OLD]["chain_config"], DOMAIN, send, OLD, ns_cache=ns_cache)
            new, _, _ = fixed_slot_bootstrap(configs[NEW]["chain_config"], DOMAIN, send, NEW, ns_cache=ns_cache)
            self.assertIsNone(old.policy_value)
            self.assertEqual(new.policy_value, policy)
            self.assertEqual((ns_cache.get(old), ns_cache.get(new)), ((), ()))
            question = {"name": NAME, "kind": "A"}
            sent_onchain = None

            def capture(origin, request):
                nonlocal sent_onchain
                reply = send(origin, request)
                if origin == OLD and request["query"]["operation"] == "record" and reply["outputs"]:
                    sent_onchain = reply
                return reply

            def client(label, transport, origins, *, cache=ns_cache, chain=None):
                return YnsClient(wasm, send=transport, allowed_origins=origins, ns_cache=cache,
                                 watermarks=SnapshotWatermarks(work / f"{label}.sqlite"),
                                 cache_policy=CachePolicy(30, 5, 30),
                                 online_policy=approved_policy(chain or configs[NEW]["chain_config"]))

            resolver = client("client", capture, [OLD, NEW], cache=NSCache(), chain=configs[OLD]["chain_config"])
            plain = resolver.resolve(question, chain_config=configs[OLD]["chain_config"])
            self.assertEqual((plain["status"], plain["value"]), ("record", "192.0.2.56"))
            self.assertEqual(plain["sources"][0]["discovery"], "configured")
            before = len(traffic)
            self.assertEqual(resolver.resolve(question, chain_config=configs[OLD]["chain_config"])["ns_source"], "cache")
            self.assertEqual(len(traffic), before)
            old_answer = sent_onchain
            absent = resolver.resolve({"name": "missing.pay.mo", "kind": "A"}, authority=old)
            self.assertEqual(absent["status"], "record_absent")
            with self.assertRaises(OnlinePolicyError):
                resolver.resolve(question, authority=new)

            static_opening = prove_record(wasm, DOMAIN, NAME, "A", configs[NEW]["zone_records"])
            self.assertEqual(_wasm(wasm, "verify_zone_record", root=new.zone_root,
                                   key={"relative": "api", "kind": "A"}, proof=static_opening)["value"], "192.0.2.56")

            def static_only(origin, request):
                if origin == OLD:
                    return old_answer
                point = new.context["outpoint"]
                return {"responseBytes": 0, "outputs": [{"txid": point["txid"], "outputIndex": point["vout"],
                                                         "context": {"status": "ready", "proof": static_opening}}]}

            result = client("no-downgrade", static_only, [OLD, NEW]).resolve(question, authority=new)
            self.assertEqual(result["status"], "evidence_unavailable")
            self.assertTrue(any("authenticated Lease output" in row["reason"] for row in result["sources"]))
            self.assertTrue(any("signed record evidence required" in row["reason"] for row in result["sources"]))

            for alteration in ("omitted", "other_lease", "old_view"):
                with self.subTest(alteration=alteration):
                    def route(_origin, request):
                        self.assertEqual(request["query"]["operation"], "route")
                        if alteration == "old_view":
                            old_view = configs[OLD]["chain_config"]["view"]
                            query = request["query"] | {"target": old_view["target"], "height": old_view["height"]}
                            return send(OLD, request | {"query": query})
                        reply = send(NEW, request)
                        offered = reply["outputs"][0]["context"]["route"]
                        if alteration == "omitted":
                            del offered["policy"]
                        else:
                            offered["policy"] = configs[OLD]["route"]["policy"]
                        return reply

                    failed = client(f"failure-{alteration}", route, [NEW], cache=NSCache()).resolve(
                        question, chain_config=configs[NEW]["chain_config"])
                    self.assertEqual((failed["status"], failed["height"], len(failed["sources"])),
                                     ("evidence_unavailable", new.height, 1))

            cert = sign_authorization(new.policy_value, new.context, _key(27))
            records = [{"key": {"relative": "api", "kind": "A"}, "value": "192.0.2.58"}]
            snapshot = sign_records(wasm, DOMAIN, new.policy_value, cert, records, sequence=1, not_before=1000,
                                    not_after=1010, ttl=6, agent_key=agent)
            backend = SignedOverlayBackend(configs[NEW], work / "new")
            self.assertEqual(backend.run("import", {"archive": {"authorization": cert, "snapshot": snapshot,
                                                                "records": records}})["status"], "accepted")
            resolver._online_policy.approve(view_binding(configs[NEW]["chain_config"]))
            signed = resolver.resolve(question, chain_config=configs[NEW]["chain_config"])
            self.assertEqual((signed["status"], signed["value"], signed["sequence"]), ("record", "192.0.2.58", 1))
            self.assertEqual(signed["control_outpoint"], new.control_outpoint)
            before = len(traffic)
            self.assertEqual(resolver.resolve(question, chain_config=configs[NEW]["chain_config"])["ns_source"], "cache")
            self.assertEqual(len(traffic), before)
            signed_absent = resolver.resolve({"name": "missing.pay.mo", "kind": "A"}, authority=new)
            self.assertEqual((signed_absent["status"], signed_absent["sequence"]), ("record_absent", 1))
            wrong_root = configs[NEW]["chain_config"] | {"root_outpoint": {"txid": "ff" * 32, "vout": 0}}
            with self.assertRaises(OnlinePolicyError):
                resolver.resolve(question, chain_config=wrong_root)

            report = os.getenv("YNS_UNIFIED_OVERLAY_REPORT")
            if report:
                with Path(report).open("x", encoding="utf-8") as output:
                    json.dump({"status": "pass", "ordinary": plain, "signed": signed, "missing": absent,
                               "signed_missing": signed_absent,
                               "rejected_downgrade": result, "route_wire": route_wire}, output, indent=2)


if __name__ == "__main__":
    unittest.main()
