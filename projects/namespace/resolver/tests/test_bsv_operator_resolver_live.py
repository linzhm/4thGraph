"""Exercise the resolver CLI and three local TLS gateways against isolated BSV nodes."""

from base64 import b64decode, b64encode
from contextlib import ExitStack
from hashlib import sha256
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
from secrets import token_hex
from select import select
from shlex import join
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from bsv_overlay_node_approval import read_overlay_approval
from bsv_signed_overlay_client import _question, loopback_lookup
from bsv_zone_io import decode, json_bytes, save_atomic
from research.live_direct_reorg_fixture import _stdin_rpc
from research.prepare_operator_www_fixture import NEW_VALUE, OLD_VALUE, QUERY, prepare_fixture
from research.regtest_operator_bootstrap import PRODUCER, read_bootstrap
from test_bsv_direct_overlay_recovery_regtest import _applied_anchor, _wait_event
from test_bsv_operator_tls_update import ORIGINS, _gateway, _local_tls, _point
from test_bsv_signed_overlay_regtest import MIRROR, NEW, OLD, _host, _stop, _submit


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "fourthgraph" / "namespace" / "bsv_operator_resolver.py"
PUBLISHER = CLI.with_name("bsv_overlay_node_approval.py")
ENV = (
    "YNS_OPERATOR_RESOLVER_BOOTSTRAP", "YNS_OPERATOR_RESOLVER_BOOTSTRAP_SHA256",
    "YNS_DIRECT_EXPORT_CHECKOUT", "YNS_DIRECT_FOURTHGRAPH", "YNS_DIRECT_ZONE_MANIFEST",
    "YNS_DIRECT_ZONE_MANIFEST_SHA256", "YNS_OVERLAY_PACKAGE_DIR",
)
BOOT_NODE = """
import json
from pathlib import Path
import sys
from verify_node import IMAGE, NODE_ARGS, node

with node(Path(sys.argv[1])) as (rpc, version):
    print(json.dumps({"container_id": rpc.container_id, "version": version,
                      "image": IMAGE, "arguments": list(NODE_ARGS)}), flush=True)
    sys.stdin.buffer.read(1)
"""
RPC = ["bitcoin-cli", "-regtest", "-datadir=/data"]


def _line(process, wait=20):
    if not select([process.stdout], [], [], wait)[0]:
        raise TimeoutError("expected a JSON line from the test process")
    line = process.stdout.readline()
    if not line:
        raise RuntimeError(f"test process closed stdout with exit {process.poll()}")
    return json.loads(line)


def _fresh_node(stack, directory, checkout, manifest):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(checkout), *args], text=True, timeout=10).strip()

    if git("rev-parse", "HEAD") != PRODUCER or git("status", "--porcelain"):
        raise ValueError("operator bootstrap requires the exact clean producer checkout")
    if manifest["producer_revision"] != PRODUCER:
        raise ValueError("block bootstrap producer differs")
    directory.mkdir()
    env = dict(os.environ, PYTHONPATH=str(checkout / "projects" / "namespace" / "reference"))
    process = subprocess.Popen([sys.executable, "-B", "-c", BOOT_NODE, str(directory)],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)

    def close():
        process.stdin.close()
        try:
            process.wait(timeout=30)
        finally:
            _stop(process)
            process.stdout.close()

    stack.callback(close)
    ready = _line(process, wait=90)
    if (ready["version"], ready["image"], ready["arguments"]) != (
            manifest["node"], manifest["node_image"], manifest["node_arguments"]):
        raise ValueError("actual isolated regtest node differs from the approved bootstrap profile")
    return SimpleNamespace(container_id=ready["container_id"])


def _node_read(node, *args):
    return subprocess.check_output(["container", "exec", node.container_id, *RPC, *args],
                                   text=True, timeout=15).strip()


def _read_command(request):
    method, params = request["method"], request["params"]
    if method == "getblockchaininfo" and params == []:
        return RPC + [method], True
    if (method == "getblockhash" and type(params) is list and len(params) == 1
            and type(params[0]) is int and 0 <= params[0] <= 114):
        return RPC + [method, str(params[0])], False
    if (method == "getblockheader" and type(params) is list and len(params) == 2
            and type(params[0]) is str and re.fullmatch(r"[0-9a-f]{64}", params[0])
            and type(params[1]) is bool):
        return RPC + [method, params[0], str(params[1]).lower()], params[1]
    raise ValueError("unexpected RPC for the isolated read-only bridge")


def _rpc_bridge(stack, node, cookie, new_target):
    """Forward only node-view read RPCs to one isolated native container."""
    credential = ("regtest:" + token_hex(32)).encode("ascii")
    with open(cookie, "xb", opener=lambda path, flags: os.open(path, flags, 0o600)) as handle:
        handle.write(credential)
    auth = "Basic " + b64encode(credential).decode("ascii")
    reached = Event()
    state = SimpleNamespace(new_tip_reads=0)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            if self.path != "/" or not compare_digest(self.headers.get("Authorization", ""), auth):
                self.send_error(403)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 64 * 1024:
                    raise ValueError("unexpected RPC request body size")
                request = decode(self.rfile.read(length))
                batched = type(request) is list
                rows = request if batched else [request]
                if not 1 <= len(rows) <= 64:
                    raise ValueError("unexpected RPC batch size")
                calls = [_read_command(row) for row in rows]
                # Use one container exec per authenticated batch. The allowed argv
                # are validated above and shell-quoted before this local bridge.
                script = "set -e\n" + "\n".join(join(argv) + "\nprintf '\\036'\n" for argv, _ in calls)
                raw = subprocess.check_output(["container", "exec", node.container_id, "/bin/sh", "-c", script],
                                              text=True, timeout=3)
                parts = raw.split("\x1e")
                if len(parts) != len(rows) + 1 or parts[-1]:
                    raise ValueError("incomplete native RPC batch")
                replies = []
                for row, (_, parsed), part in zip(rows, calls, parts):
                    result = json.loads(part) if parsed else part.strip()
                    replies.append({"id": row["id"], "error": None, "result": result})
                    if row["method"] == "getblockchaininfo" and result["bestblockhash"] == new_target:
                        state.new_tip_reads += 1
                        if state.new_tip_reads >= 2:
                            reached.set()
            except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
                self.send_error(502)
                return
            body = json_bytes(replies if batched else replies[0])
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except BrokenPipeError:
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    stack.callback(server.server_close)
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()

    def stop():
        server.shutdown()
        thread.join()

    stack.callback(stop)
    return f"http://127.0.0.1:{server.server_port}", reached


def _provider_publisher(stack, directory, config, node, new_target):
    directory.mkdir()
    namespace, approval, stage, cookie = (directory / name for name in (
        "namespace.json", "approval.json", "stage.json", "cookie"))
    namespace.write_bytes(json_bytes(config))
    rpc_url, _ = _rpc_bridge(stack, node, cookie, new_target)
    log, error = directory / "approval.stdout", directory / "approval.stderr"
    process = subprocess.Popen(
        [sys.executable, str(PUBLISHER), str(namespace), str(approval), "--rpc-url", rpc_url,
         "--rpc-cookie", str(cookie), "--interval", "1", "--lease-ms", "30000", "--max-view-age", "1800",
         "--assume-ready-regtest"],
        stdout=stack.enter_context(log.open("wb")), stderr=stack.enter_context(error.open("wb")),
    )
    stack.callback(_stop, process)
    return SimpleNamespace(process=process, file=approval, stage=stage, log=log, error=error)


@unittest.skipUnless(all(os.getenv(name) for name in ENV),
                     "requires an approved raw regtest bootstrap, node producer, Zone WASM and Overlay package")
class LiveOperatorResolverTest(unittest.TestCase):
    def test_native_node_advance_rejects_exact_stale_gateway_response(self):
        self._exercise(independent=False)

    @unittest.skipUnless(os.getenv("YNS_TEST_OPERATOR_INDEPENDENT_NODES") == "1",
                         "requires explicit opt-in for four isolated Apple Container nodes")
    def test_provider_nodes_and_resolver_advance_independently(self):
        self._exercise(independent=True)

    def _exercise(self, *, independent):
        fixture = Path(os.environ["YNS_OPERATOR_RESOLVER_BOOTSTRAP"]).resolve(strict=True)
        manifest_sha = os.environ["YNS_OPERATOR_RESOLVER_BOOTSTRAP_SHA256"]
        manifest, block_bytes = read_bootstrap(fixture, manifest_sha)

        wasm = SimpleNamespace(manifest=Path(os.environ["YNS_DIRECT_ZONE_MANIFEST"]),
                               manifest_sha256=os.environ["YNS_DIRECT_ZONE_MANIFEST_SHA256"])
        configs, chains, leases, _, _ = prepare_fixture(
            fixture, wasm, os.environ["YNS_DIRECT_FOURTHGRAPH"],
            manifest["files"]["view.json"]["sha256"], manifest["files"]["evidence.json"]["sha256"])
        selected = {branch: {key: config["view"][key] for key in ("target", "height")}
                    for branch, config in chains.items()}
        for branch, height in (("old", 112), ("new", 114)):
            boundary = manifest["boundaries"][branch]
            self.assertEqual(selected[branch], {"target": boundary["block_hash"], "height": height})
            self.assertEqual(_point(leases[branch]["lease_outpoint"]), boundary["lease_outpoint"])

        with TemporaryDirectory(prefix="yns-resolver-live-") as directory, ExitStack() as stack:
            work = Path(directory)
            producer = Path(os.environ["YNS_DIRECT_EXPORT_CHECKOUT"])

            def submit_range(node, start, stop, branch):
                for index in range(start, stop):
                    self.assertIn(_stdin_rpc(node, "submitblock", block_bytes[index].hex()), ("", "null"), index + 1)
                self.assertEqual((_node_read(node, "getblockcount"), _node_read(node, "getbestblockhash")),
                                 (str(stop), selected[branch]["target"]))
                other = "old" if branch == "new" else "new"
                actual = _node_read(node, "gettxout", leases[branch]["lease_outpoint"]["txid"], "0", "false")
                coin = json.loads(actual)
                self.assertEqual((coin["bestblock"], coin["confirmations"],
                                  sha256(bytes.fromhex(coin["scriptPubKey"]["hex"])).hexdigest()),
                                 (selected[branch]["target"], 1, manifest["boundaries"][branch]["lease_lock_sha256"]))
                self.assertIn(_node_read(node, "gettxout", leases[other]["lease_outpoint"]["txid"], "0", "false"),
                              ("", "null"))

            def boot(label):
                node = _fresh_node(stack, work / f"node-{label}", producer, manifest)
                self.assertEqual((_node_read(node, "getblockcount"), _node_read(node, "getblockhash", "0"),
                                  _node_read(node, "getconnectioncount")), ("0", manifest["genesis"], "0"))
                submit_range(node, 0, 112, "old")
                return node

            node = boot("resolver")
            provider_nodes = {}
            if independent:
                provider_nodes = {origin: boot(label) for origin, label in zip(ORIGINS, ("a", "b", "c"))}
                self.assertEqual(len({item.container_id for item in (node, *provider_nodes.values())}), 4)

            def approved(publisher, branch):
                expected = selected[branch]
                _wait_event(publisher.process, publisher.log, publisher.error,
                            status="approved", target=expected["target"])
                view, generation = read_overlay_approval(publisher.file)
                self.assertEqual(view, configs[branch]["view"])
                self.assertIsNotNone(generation)
                return generation

            def durable(directory, branch):
                outpoint = _point(leases[branch]["lease_outpoint"])
                self.assertEqual(_applied_anchor(directory / "overlay.sqlite", outpoint),
                                 (1, selected[branch]["height"], selected[branch]["target"]))

            rpc_cookie = work / "cookie"
            rpc_url, independently_observed = _rpc_bridge(stack, node, rpc_cookie, selected["new"]["target"])
            gateways, sources, publishers, hosts = {}, {}, {}, {}
            for origin, label in zip(ORIGINS, ("a", "b", "c")):
                branch = "new" if origin == MIRROR and not independent else "old"
                config = configs[branch]
                directory = work / label
                if independent:
                    publisher = publishers[origin] = _provider_publisher(
                        stack, directory, config, provider_nodes[origin], selected["new"]["target"])
                    approved(publisher, branch)
                    with patch.dict(os.environ, {"YNS_OVERLAY_LIVE_APPROVAL": "1",
                                                "YNS_OVERLAY_RECOVERY_VIEW": str(publisher.file),
                                                "YNS_OVERLAY_RECOVERY_STAGE": str(publisher.stage)}):
                        process, overlay = _host(stack, directory, config, resume=True)
                    durable(directory, branch)
                    hosts[origin] = (process, overlay, directory)
                else:
                    _, overlay = _host(stack, directory, config)
                    _submit(overlay, b64decode(config["payload"]["route"]["beef_b64"], validate=True).hex())
                context, ca = _local_tls(directory)
                gateways[origin] = _gateway(stack, context, overlay)
                sources[origin] = {"endpoint": gateways[origin].endpoint, "tls_ca": str(ca.relative_to(work))}
            source_path = work / "sources.json"
            source_path.write_bytes(json_bytes(sources))
            resolver_log = work / "resolver.stderr"
            command = [sys.executable, str(CLI), str(work / "a" / "provider.json"), str(source_path),
                       "--rpc-url", rpc_url, "--rpc-cookie", str(rpc_cookie), "--watermarks",
                       str(work / "resolver.sqlite"), "--poll-interval", "0.25"]
            with resolver_log.open("wb") as stderr:
                resolver = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr)
                stack.callback(resolver.stdin.close)
                stack.callback(resolver.stdout.close)
                stack.callback(_stop, resolver)

                def read_resolver():
                    try:
                        return _line(resolver)
                    except (TimeoutError, RuntimeError) as error:
                        self.fail(f"{error}; resolver stderr {resolver_log.read_bytes()[-1024:]!r}")

                self.assertEqual(read_resolver(), {"status": "ready", "view": selected["old"]})

                def probe(**kwargs):
                    resolver.stdin.write(json_bytes(QUERY | kwargs) + b"\n")
                    resolver.stdin.flush()
                    return read_resolver()

                def answer(probe_result, branch):
                    self.assertEqual((probe_result["status"], probe_result["view"]), ("ok", selected[branch]),
                                     probe_result)
                    actual = probe_result["answer"]
                    self.assertEqual((actual["status"], actual["value"], actual["control_outpoint"]),
                                     ("record", OLD_VALUE if branch == "old" else NEW_VALUE,
                                      _point(leases[branch]["lease_outpoint"])))
                    return actual

                cold = probe()
                self.assertGreater(answer(cold, "old")["ttl"], 0)
                self.assertEqual([row["origin"] for row in cold["overlay_attempts"]], [OLD])
                compare = probe(compare_sources=True)
                compared = answer(compare, "old")
                first_b = next(row for row in compare["overlay_attempts"] if row["origin"] == NEW)
                verified_b = next(row for row in compared["sources"] if row["origin"] == NEW)
                retained_b = gateways[NEW].captured
                self.assertTrue(retained_b and retained_b[0] == 200 and retained_b[2])
                self.assertEqual((verified_b["status"], verified_b.get("bytes")), ("verified", len(retained_b[2])))
                old_digest = sha256(retained_b[2]).hexdigest()
                self.assertEqual(first_b["response_body_sha256"], old_digest)
                for gateway in gateways.values():
                    gateway.last = None
                warm = probe()
                warm_answer = answer(warm, "old")
                self.assertEqual(warm_answer["ns_source"], "cache")
                self.assertEqual(warm["overlay_attempts"], [])
                self.assertTrue(all(gateway.last is None for gateway in gateways.values()))

                gateways[NEW].mode = "replay"
                if independent:
                    old_question = _question("mo", **selected["old"], operation="route",
                                             authority_profile=configs["old"]["profile"], **QUERY)
                    # A independently observes the new tip without replacement evidence.
                    submit_range(provider_nodes[OLD], 112, 114, "new")
                    approved(publishers[OLD], "new")
                    self.assertEqual(loopback_lookup(hosts[OLD][1], old_question)["outputs"], [])
                    # B still serves its independently confirmed H112 route.
                    approved(publishers[NEW], "old")
                    self.assertEqual(len(loopback_lookup(hosts[NEW][1], old_question)["outputs"]), 1)
                    # C activates evidence using its own node approval and storage.
                    submit_range(provider_nodes[MIRROR], 112, 114, "new")
                    mirror = publishers[MIRROR]
                    generation = approved(mirror, "new")
                    process, _, directory = hosts[MIRROR]
                    baseline = (directory / "provider.json").read_bytes()
                    save_atomic(mirror.stage, json_bytes({
                        "baseline_sha256": sha256(baseline).hexdigest(),
                        "approval_generation": generation, "config": configs["new"],
                    }))
                    _wait_event(process, directory / "host.stdout", directory / "host.stderr",
                                status="view_activated", target=selected["new"]["target"])
                    durable(directory, "new")
                submit_range(node, 112, 114, "new")
                self.assertTrue(independently_observed.wait(25), "resolver must poll the new tip without a query")
                deadline = monotonic() + 10
                while True:
                    current = probe()
                    if current["view"] == selected["new"] and current["status"] == "ok":
                        break
                    if monotonic() >= deadline:
                        self.fail(f"resolver did not adopt the independently observed view: {current}")
                    sleep(0.1)
                self.assertLess(current["started_monotonic_s"] - compare["started_monotonic_s"], 600)
                if independent:
                    self.assertLess(current["started_monotonic_s"] - warm["started_monotonic_s"],
                                    warm_answer["ttl"])
                self.assertEqual([(row["origin"], row["status"]) for row in answer(current, "new")["sources"]],
                                 [(OLD, "unavailable"), (NEW, "unavailable"), (MIRROR, "verified")])
                self.assertEqual([row["origin"] for row in current["overlay_attempts"]], list(ORIGINS))
                old_reply, replayed, verified = current["overlay_attempts"]
                self.assertEqual((old_reply["status"], old_reply["encoded_response_bytes"]), ("received", 7))
                self.assertEqual((replayed["response_body_sha256"], replayed["encoded_response_bytes"]),
                                 (old_digest, len(retained_b[2])))
                self.assertEqual(gateways[NEW].captured, retained_b)
                self.assertEqual(verified["response_body_sha256"], gateways[MIRROR].last["response_body_sha256"])
                node_views = {}
                for role, actual_node in (("resolver", node), *provider_nodes.items()):
                    info = json.loads(_node_read(actual_node, "getblockchaininfo"))
                    branch = "old" if role == NEW else "new"
                    observed = {"target": info["bestblockhash"], "height": info["blocks"]}
                    self.assertEqual(observed, selected[branch])
                    self.assertEqual(_node_read(actual_node, "getconnectioncount"), "0")
                    node_views[role] = observed
                report_var = ("YNS_OPERATOR_INDEPENDENT_NODES_REPORT" if independent
                              else "YNS_OPERATOR_RESOLVER_LIVE_REPORT")
                if report := os.getenv(report_var):
                    with Path(report).open("xb") as output:
                        scope = ("four isolated local regtest nodes and three TLS gateways" if independent
                                 else "local isolated node and three TLS gateways")
                        output.write(json_bytes({"scope": scope,
                                                 "manifest_sha256": manifest_sha, "node": manifest["node"],
                                                 "node_views": node_views,
                                                 "cold": cold, "compare": compare, "warm": warm, "new_view": current,
                                                 "old_replay_sha256": old_digest}) + b"\n")
