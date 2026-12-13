"""Exercise the official OverlayExpress and SDK paths with three local hosts."""

from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
import unittest
from urllib.request import Request, urlopen

from cryptography.hazmat.primitives.asymmetric import ec

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "fourthgraph" / "namespace"))
sys.path.insert(0, str(ROOT / "fourthgraph" / "paired_auction"))
from bsv_mosaic_yns_client import YnsClient
from bsv_offchain_resolution import sign_records
from bsv_self_verifying_lookup import make_evidence
from bsv_signed_overlay_backend import SignedOverlayBackend
from bsv_signed_overlay_client import fixed_slot_bootstrap, loopback_lookup, reconcile
from bsv_signed_zone_discovery import INDEX_KEY, NSCache, format_ynsindex
from bsv_zone_io import wasm_state as _wasm
from yns_cache import CachePolicy
from yns_offchain_watermark import SnapshotWatermarks
from yns_online_policy import OnlinePolicy, ViewBinding
from yns_offchain_wire import compressed_public_key, make_policy, sign_authorization
from zone_regtest import CHILD_BIDDER_SCALAR, run


BASE_REQUIRED = ("YNS_OFFCHAIN_4THGRAPH", "YNS_OFFCHAIN_NATIVE", "YNS_OFFCHAIN_MANIFEST", "YNS_OFFCHAIN_MANIFEST_SHA256")
NAMESPACE_REQUIRED = ("YNS_NAMESPACE_PAIR_MANIFEST", "YNS_NAMESPACE_PAIR_SHA256",
                      "YNS_NAMESPACE_LEASE_MANIFEST", "YNS_NAMESPACE_LEASE_SHA256")
REQUIRED = BASE_REQUIRED + NAMESPACE_REQUIRED
FIXTURE = os.getenv("YNS_SIGNED_OVERLAY_FIXTURE")
DOMAIN = "pay.mo"
NAME = "api.pay.mo"
OLD = "https://old.yns.test"
NEW = "https://new.yns.test"
MIRROR = "https://mirror.yns.test"


def view_binding(chain):
    root, view = chain["root_outpoint"], chain["view"]
    return ViewBinding(chain["chain"], root["txid"], root["vout"], chain["rules"],
                       view["target"], view["height"])


def approved_policy(chain):
    """Explicit frozen regtest clock; not a live time or chain selector."""
    policy = OnlinePolicy(clock=lambda: 0, utc=lambda: (1004, 1004), max_view_age=300,
                          max_utc_width=1, clock_slack=0)
    policy.approve(view_binding(chain))
    return policy


def _key(scalar):
    return ec.derive_private_key(scalar, ec.SECP256K1())


def _config(directory):
    if FIXTURE:
        return json.loads(Path(FIXTURE).read_bytes()), "https://official.yns.test", None
    checkout, binary, manifest = (Path(os.environ[name]).resolve() for name in REQUIRED[:3])
    pin = os.environ[REQUIRED[3]]
    if sha256(manifest.read_bytes()).hexdigest() != pin:
        raise ValueError("fixture WASM manifest digest does not match")
    wasm = SimpleNamespace(manifest=manifest, manifest_sha256=pin)
    policy = make_policy(agent_pubkey=compressed_public_key(_key(33)), not_before=1000, policy_not_after=1050,
                         max_record_lifetime=30, max_advertised_ttl=20, record_types=["A"])
    node = directory / "node"
    node.mkdir()
    history = run(checkout, binary, node, child_policy=policy, child_index=format_ynsindex([OLD, NEW]), child_bid=True)
    view = {key: history[key] for key in ("checkpoint", "headers", "transaction_counts", "target", "height")}
    chain_config = {"fourthgraph": str(checkout), "manifest": str(manifest), "manifest_sha256": pin, "view": view,
                    "root_outpoint": history["parent"]["root_outpoint"], "rules": history["rules"], "chain": history["chain_id"]}
    route = {role: {k: v for k, v in history[role].items() if k != "records"} for role in ("parent", "child")}
    route["policy"] = _wasm(wasm, "prove_leased_zone", name=DOMAIN, kind="YNSOFFLINE",
                            parent_records=history["parent"]["records"], child_records=history["child"]["records"])
    index_proof = _wasm(wasm, "prove_zone_record", records=history["child"]["records"], key=INDEX_KEY)
    return {"chain_config": chain_config, "route": route, "index_proof": index_proof,
            "time_low": 1004, "time_high": 1004}, NEW, history["child_auction"]


def _stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _host(stack, directory, config, *, resume=False):
    directory.mkdir(exist_ok=resume)
    config_path = directory / "provider.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    stdout_path = directory / "host.stdout"
    stdout = stack.enter_context(stdout_path.open("wb"))
    log = directory / "host.stderr"
    stderr = stack.enter_context(log.open("wb"))
    process = subprocess.Popen(["node", str(ROOT / "fourthgraph/namespace/overlay/host.mjs"), sys.executable,
                                str(config_path), str(directory / "overlay.sqlite"), str(port)],
                               stdout=stdout, stderr=stderr, env=dict(os.environ, YNS_OVERLAY_REPLICA_ORIGIN=MIRROR))
    stack.callback(_stop, process)
    deadline = monotonic() + 20
    while True:
        if process.poll() is not None or monotonic() >= deadline:
            raise RuntimeError(log.read_text(errors="replace")[-4000:])
        if f'{{"status":"ready","port":{port}}}\n' in stdout_path.read_text(encoding="utf-8"):
            break
        sleep(0.1)
    return process, f"http://127.0.0.1:{port}"


def _submit(address, beef):
    request = Request(address + "/submit", data=bytes.fromhex(beef), method="POST",
                      headers={"Content-Type": "application/octet-stream", "X-Topics": '["tm_yns_lease_v1"]'})
    with urlopen(request, timeout=15) as response:
        return json.load(response)["tm_yns_lease_v1"]


@unittest.skipUnless(os.getenv("YNS_OVERLAY_PACKAGE_DIR") and (FIXTURE or all(os.getenv(k) for k in REQUIRED)),
                     "provide the Overlay package and a retained fixture, or regtest paths and local namespace package approvals")
class SignedOverlayRegtest(unittest.TestCase):
    def test_three_official_hosts_reconcile_and_resolve_after_shutdown(self):
        with TemporaryDirectory(prefix="yns-signed-overlay-") as name, ExitStack() as stack:
            work = Path(name)
            config, new_origin, auction = _config(work)
            origins = (OLD, new_origin, MIRROR)
            processes, addresses, services = {}, {}, {}
            for alias, role in zip(origins, ("old", "new", "mirror")):
                provider = config | {"store": "provider.sqlite"}
                directory = work / role
                processes[alias], addresses[alias] = _host(stack, directory, provider)
                services[alias] = SignedOverlayBackend(provider, directory)
                vout = services[alias].authority.context["outpoint"]["vout"]
                self.assertEqual(_submit(addresses[alias], config["route"]["child"]["beef"])["outputsToAdmit"], [vout])

            authority = services[OLD].authority
            if auction is not None:
                self.assertEqual(authority.owner_hash160, auction["winner_hash160"])
            cert = sign_authorization(authority.policy_value, authority.context, _key(CHILD_BIDDER_SCALAR if auction else 20))
            for alias, sequence, value in ((OLD, 1, "192.0.2.57"), (new_origin, 2, "192.0.2.58")):
                provider = services[alias]
                records = [{"key": {"relative": "api", "kind": "A"}, "value": value}]
                snapshot = sign_records(provider.wasm, DOMAIN, authority.policy_value, cert, records,
                                        sequence=sequence, not_before=1000, not_after=1010, ttl=8, agent_key=_key(33))
                archive = {"authorization": cert, "snapshot": snapshot, "records": records}
                self.assertEqual(provider.run("import", {"archive": archive})["status"], "accepted")

            traffic = []
            evidence_from_mirror = {}

            def send(origin, question):
                result = loopback_lookup(addresses[origin], question)
                operation = question["query"].get("operation", question["service"])
                traffic.append({"origin": origin, "operation": operation,
                                "request_bytes": result["requestBytes"], "response_bytes": result["responseBytes"]})
                if origin == MIRROR and operation in ("route", "record") and len(result["outputs"]) == 1:
                    evidence_from_mirror[operation] = result["outputs"][0]["context"]
                return result

            def hints(question):
                response = send(MIRROR, question)
                return {"type": "output-list", "outputs": [
                    {"context": list(json.dumps(output["context"]).encode())} for output in response["outputs"]
                ]}

            def client(label, cache, providers=origins, transport=send):
                return YnsClient(services[MIRROR].wasm, send=transport, allowed_origins=providers, ns_cache=cache,
                                 watermarks=SnapshotWatermarks(work / f"{label}.sqlite"), cache_policy=CachePolicy(30, 5, 30),
                                 overlay_lookup=hints, online_policy=approved_policy(config["chain_config"]))

            initial = reconcile(services[MIRROR], send, OLD)
            self.assertEqual((initial["status"], initial["sequence"]), ("accepted", 1))
            view = config["chain_config"]
            compare_cache = NSCache()
            head, _, _ = fixed_slot_bootstrap(view, DOMAIN, send, OLD, ns_cache=compare_cache)
            query = {"name": NAME, "kind": "A"}
            compared = client("comparison", compare_cache).resolve(query | {"compare_sources": True}, authority=head)
            self.assertEqual((compared["sequence"], compared["value"]), (2, "192.0.2.58"))
            self.assertEqual(next(row["sequence"] for row in compared["sources"] if row["origin"] == MIRROR), 1)
            recovered = reconcile(services[MIRROR], send, new_origin)
            self.assertEqual((recovered["status"], recovered["sequence"]), ("accepted", 2))
            repeated = reconcile(services[MIRROR], send, new_origin)
            self.assertEqual((repeated["status"], repeated["archive_bytes"]), ("duplicate", 0))
            route_attempts = []

            def send_first_route(origin, request):
                if request["query"].get("operation") == "route":
                    route_attempts.append(origin)
                    if len(route_attempts) > 1:
                        raise TimeoutError("fixture route became unavailable after the verified opening")
                return send(origin, request)

            with_no_ns_cache = client("ttl-zero", NSCache(ttl=0), providers=(MIRROR, OLD, new_origin),
                                      transport=send_first_route).resolve(query, chain_config=view)
            self.assertEqual(route_attempts, [MIRROR])
            official = next(origin for origin in compare_cache.get(head) if origin in origins)
            self.assertEqual((with_no_ns_cache["sources"][0]["discovery"], with_no_ns_cache["sources"][0]["origin"]),
                             ("ynsindex", official))

            _stop(processes[OLD])
            _stop(processes[new_origin])
            boundary = len(traffic)
            cold_cache = NSCache()
            cold_head, _, _ = fixed_slot_bootstrap(view, DOMAIN, send, MIRROR, ns_cache=cold_cache)
            cold_client = client("cold", cold_cache)
            cold = cold_client.resolve(query, authority=cold_head)
            self.assertEqual((cold["sequence"], cold["value"]), (2, "192.0.2.58"))
            cold_traffic = traffic[boundary:]
            self.assertEqual([row["operation"] for row in cold_traffic], ["route", "ls_yns_index", "record"])
            self.assertTrue(all(row["origin"] == MIRROR for row in cold_traffic))
            self.assertTrue(any(item["origin"] == MIRROR and item["status"] == "verified"
                                and item["discovery"] == "overlay" for item in cold["sources"]))
            cached = cold_client.resolve(query, authority=cold_head)
            self.assertEqual((cached["ns_source"], traffic[boundary:]), ("cache", cold_traffic))

            # A fresh verifier receives detached evidence and its own approval
            # after all of the serving processes have stopped.
            _stop(processes[MIRROR])
            bundle = work / "public-evidence.json"
            route = evidence_from_mirror["route"]
            packet = evidence_from_mirror["record"]["packet"]
            proof = make_evidence(route["route"], packet, index_proof=route["index_proof"])
            bundle.write_bytes(proof)
            approval = work / "local-approval.json"
            approval.write_text(json.dumps(view), encoding="utf-8")
            local_approval = approval.read_bytes()
            verify = [sys.executable, "-B", str(ROOT / "fourthgraph/namespace/bsv_self_verifying_lookup.py"),
                      "--local-approval", str(approval), "--evidence", str(bundle), "--apex", DOMAIN,
                      "--name", NAME, "--kind", "A", "--utc-lower", "1004", "--utc-upper", "1004"]
            offline = json.loads(subprocess.check_output(verify, timeout=30))
            self.assertEqual((offline["value"], offline["sequence"], offline["control_outpoint"]),
                             (cold["value"], cold["sequence"], cold["control_outpoint"]))

            tampered = json.loads(proof)
            tampered["record"]["proof"]["value"] = "192.0.2.99"
            bundle.write_text(json.dumps(tampered), encoding="utf-8")
            rejected = subprocess.run(verify, capture_output=True, text=True, timeout=30)
            self.assertEqual(rejected.returncode, 2)
            self.assertIn("WASM rejected", rejected.stderr)
            bundle.write_bytes(proof)
            approval.write_text(json.dumps(view | {"root_outpoint": {"txid": "ff" * 32, "vout": 0}}),
                                encoding="utf-8")
            wrong_root = subprocess.run(verify, capture_output=True, text=True, timeout=30)
            self.assertEqual(wrong_root.returncode, 2)
            self.assertIn("approved Root", wrong_root.stderr)

            evidence_dir = os.getenv("YNS_SELF_VERIFY_EVIDENCE_DIR")
            if evidence_dir:
                output = Path(evidence_dir)
                output.mkdir()
                (output / "public-evidence.json").write_bytes(proof)
                (output / "local-approval.json").write_bytes(local_approval)

            report_path = os.getenv("YNS_SIGNED_OVERLAY_REPORT")
            if report_path:
                report = {"status": "pass", "initial": initial, "comparison": compared, "recovered": recovered,
                          "duplicate": repeated, "cold": cold, "cold_traffic": cold_traffic, "traffic": traffic,
                          "auction": auction, "offline": {"result": offline, "proof_bytes": len(proof),
                                                           "all_sources_stopped": True}}
                with Path(report_path).open("x", encoding="utf-8") as output:
                    output.write(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    unittest.main()
