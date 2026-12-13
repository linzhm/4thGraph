#!/usr/bin/env python3
"""Resolve YNS over operator-approved Overlay gateways and a local regtest node."""

from argparse import ArgumentParser
from hashlib import sha256
from math import isfinite
import os
from pathlib import Path
import signal
from sqlite3 import Error as SQLiteError
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, time
from types import SimpleNamespace

from bsv_direct_compact import CompactProvenance
from bsv_direct_lookup import _check_profile
from bsv_mosaic_yns_client import YnsClient
from bsv_node_view import LocalNodeView, ordered_batch_rpc
from bsv_overlay_node_approval import NodeApprovalPublisher, _CookieRPC, _regtest_readiness, read_overlay_approval
from bsv_signed_overlay_backend import MAX_CONFIG_BYTES
from bsv_signed_overlay_client import ERRORS, operator_overlay_lookup
from bsv_signed_zone_discovery import NSCache
from bsv_zone_io import decode, json_bytes, read_bounded
from yns_cache import CachePolicy
from yns_offchain_watermark import SnapshotWatermarks
from yns_online_policy import OnlinePolicy, ViewBinding


MAX_QUERY_BYTES = 4096
MAX_SOURCES_BYTES = 64 * 1024
NODE_LEASE_MS = 10_000
PROBE_ERRORS = (*ERRORS, SQLiteError)
HTTP_METRICS = {
    "requestBytes": "request_bytes",
    "responseBytes": "encoded_response_bytes",
    "decodedResponseBytes": "decoded_response_bytes",
    "responseBodySha256": "response_body_sha256",
    "contentEncoding": "content_encoding",
    "elapsedMs": "http_elapsed_ms",
}


class _ResolverRPC(_CookieRPC):
    def __init__(self, url, cookie, stop):
        super().__init__(url, cookie)
        self.stop = stop

    def exchange(self, request):
        if self.stop.is_set():
            raise OSError("node view polling stopped")
        return super().exchange(request)


def _namespace(path):
    path = path.resolve(strict=True)
    config = decode(read_bounded(path, MAX_CONFIG_BYTES))
    _check_profile(config)
    checkpoint = config["checkpoint"] if "checkpoint" in config else config["view"]["checkpoint"]
    base = {key: config[key] for key in ("profile", "chain", "root_outpoint", "rules")}
    root = base["root_outpoint"]
    ViewBinding(base["chain"], root["txid"], root["vout"], base["rules"],
                checkpoint["block_hash"], checkpoint["height"])

    fields = {"fourthgraph": "YNS_DIRECT_FOURTHGRAPH", "manifest": "YNS_DIRECT_ZONE_MANIFEST",
              "manifest_sha256": "YNS_DIRECT_ZONE_MANIFEST_SHA256"}
    tools = {}
    for field, variable in fields.items():
        value = config.get(field, os.getenv(variable))
        if type(value) is not str or not value:
            raise ValueError(f"approve {field} in the namespace configuration or {variable}")
        tools[field] = value
    checkout = (path.parent / tools["fourthgraph"]).resolve(strict=True)
    manifest = (path.parent / tools["manifest"]).resolve(strict=True)
    if not checkout.is_dir() or sha256(read_bounded(manifest, MAX_CONFIG_BYTES)).hexdigest() != tools["manifest_sha256"]:
        raise ValueError("namespace verifier path or approved Zone manifest digest differs")
    return base | {"fourthgraph": str(checkout)}, checkpoint, SimpleNamespace(
        manifest=manifest, manifest_sha256=tools["manifest_sha256"])


def _live_view(approval):
    view, generation = read_overlay_approval(approval)
    if generation is None:
        raise ValueError("live node approval required")
    return {"target": view["target"], "height": view["height"]}, generation


def _probe(raw, reader, client, approval, attempts):
    started = monotonic()
    attempts.clear()
    view = None
    try:
        request = decode(raw)
        selected = _live_view(approval)
        view, _ = selected
        answer = reader.resolve(client, request)
        if (_live_view(approval) != selected
                or any(answer.get(key) != value for key, value in view.items())):
            raise ValueError("selected node view changed during resolution")
        result = {"status": "ok", "answer": answer}
    except PROBE_ERRORS as error:
        result = {"status": "error", "reason": str(error)[:256]}
    return {**result, "view": view, "started_monotonic_s": started,
            "elapsed_ms": round((monotonic() - started) * 1000, 3),
            "overlay_attempts": list(attempts)}


def _emit(value):
    sys.stdout.buffer.write(json_bytes(value) + b"\n")
    sys.stdout.buffer.flush()


def _poll_views(publisher, stop, interval):
    try:
        while not stop.wait(interval):
            publisher.poll()
    finally:
        publisher.revoke()


def _run(args):
    base, checkpoint, wasm = _namespace(args.namespace_cfg)
    pins = CompactProvenance.from_environment() if args.compact_provenance else None
    sources_path = args.sources.resolve(strict=True)
    sources = decode(read_bounded(sources_path, MAX_SOURCES_BYTES))
    lookup = operator_overlay_lookup(sources, directory=sources_path.parent)
    attempts = []

    def send(origin, question):
        row = {"origin": origin}
        attempts.append(row)
        started = monotonic()
        try:
            answer = lookup(origin, question)
            row.update((label, answer[metric]) for metric, label in HTTP_METRICS.items() if metric in answer)
            row["status"] = "received"
            return answer
        except ERRORS:
            row["status"] = "transport_error"
            raise
        finally:
            row["elapsed_ms"] = round((monotonic() - started) * 1000, 3)

    stop = Event()
    rpc = _ResolverRPC(args.rpc_url, args.rpc_cookie, stop)
    policy = OnlinePolicy(clock=monotonic, utc=lambda: (time(), time()), max_view_age=args.max_view_age,
                          max_utc_width=0.5, clock_slack=1)
    reader = LocalNodeView(policy=policy, rpc=rpc, chain_config=base, checkpoint=checkpoint,
                           readiness=_regtest_readiness, rpc_batch=ordered_batch_rpc(rpc.exchange))
    client = YnsClient(wasm, send=send, allowed_origins=list(sources), ns_cache=NSCache(),
                       watermarks=SnapshotWatermarks(args.watermarks),
                       cache_policy=CachePolicy(args.ttl, min(args.ttl, 5), args.ttl), online_policy=policy,
                       compact_provenance=pins)

    with TemporaryDirectory(prefix="yns-resolver-approval-") as directory:
        approval = Path(directory) / "approval.json"
        publisher = NodeApprovalPublisher(reader, approval, lease_ms=NODE_LEASE_MS)
        first = publisher.poll()
        view = {key: first[key] for key in ("target", "height")} if first["status"] == "approved" else None
        poller = Thread(target=_poll_views, args=(publisher, stop, args.poll_interval), name="yns-node-view")
        poller.start()
        try:
            _emit({"status": "ready", "view": view})
            while raw := sys.stdin.buffer.readline(MAX_QUERY_BYTES + 1):
                if len(raw) > MAX_QUERY_BYTES or not raw.endswith(b"\n"):
                    _emit({"status": "error", "reason": "incomplete or oversized query line"})
                    return 2
                _emit(_probe(raw, reader, client, approval, attempts))
        finally:
            stop.set()
            poller.join()
    return 0


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("namespace_cfg", type=Path, help="operator-approved namespace and checkpoint")
    parser.add_argument("sources", type=Path, help="locally approved logical origins and HTTPS trust roots")
    parser.add_argument("--rpc-url", required=True, help="local regtest node RPC origin")
    parser.add_argument("--rpc-cookie", required=True, type=Path)
    parser.add_argument("--watermarks", required=True, type=Path, help="private persistent SQLite path")
    parser.add_argument("--compact-provenance", action="store_true", help="use the locally pinned V8 verifier")
    parser.add_argument("--ttl", type=int, default=600)
    parser.add_argument("--max-view-age", type=float, default=1800)
    parser.add_argument("--poll-interval", type=float, default=1)
    args = parser.parse_args()

    if not 0.1 <= args.poll_interval < NODE_LEASE_MS / 1000:
        parser.error("poll interval must be at least 0.1 seconds and shorter than the node approval lease")
    if args.ttl < 0 or not isfinite(args.max_view_age) or args.max_view_age <= args.poll_interval:
        parser.error("TTL must be non-negative and maximum view age must exceed the poll interval")
    if args.watermarks.resolve() in {path.resolve() for path in (args.namespace_cfg, args.sources, args.rpc_cookie)}:
        parser.error("watermarks must have a separate private path")

    def terminate(_signum, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, terminate)
    try:
        return _run(args)
    except (BrokenPipeError, KeyboardInterrupt):
        return 0
    except PROBE_ERRORS as error:
        print(str(error)[:256], file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
