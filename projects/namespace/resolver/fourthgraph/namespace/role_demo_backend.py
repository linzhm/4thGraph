#!/usr/bin/env python3
"""Loopback roles over a caller-approved regtest view."""
import argparse
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import re
from types import SimpleNamespace
from urllib.parse import urlsplit

from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES, direct_signed_authority
from bsv_mosaic_yns_client import YnsClient
from bsv_online_admission import authority_binding
from bsv_signed_overlay_client import ERRORS, direct_route, fixed_slot_bootstrap, loopback_lookup
from bsv_signed_zone_discovery import NSCache, configured_origins
from bsv_zone_io import check_query
from role_demo_update import PreviewStale
from yns_cache import CachePolicy
from yns_offchain_watermark import SnapshotWatermarks
from yns_online_policy import OnlinePolicy, ViewBinding

SCHEMA = "yns.role-demo/1"
LOOPBACK = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})\Z")


def load_config(path, digest):
    raw = Path(path).read_bytes()
    if len(raw) > 4 * 1024 * 1024 or sha256(raw).hexdigest() != digest:
        raise ValueError("configuration digest mismatch or size exceeded")
    config = json.loads(raw)
    fields = {"schema", "chain_config", "providers", "time_low", "time_high", "name", "kind", "watermark_dir"}
    if type(config) is not dict or set(config) != fields or config["schema"] != SCHEMA:
        raise ValueError("invalid demo configuration")
    providers = config["providers"]
    if type(providers) is not dict or not providers:
        raise ValueError("configure at least one provider")
    configured_origins(list(providers))
    for address in providers.values():
        match = LOOPBACK.fullmatch(address) if isinstance(address, str) else None
        if match is None or int(match[1]) > 65535:
            raise ValueError("provider destinations must be loopback HTTP origins")
    if len(set(providers.values())) != len(providers):
        raise ValueError("each provider needs a distinct local destination")
    if (type(config["time_low"]) is not int or type(config["time_high"]) is not int
            or not 0 <= config["time_low"] <= config["time_high"]):
        raise ValueError("invalid host-approved UTC interval")
    if not isinstance(config["chain_config"], dict) or not isinstance(config["name"], str) or not isinstance(config["kind"], str):
        raise ValueError("invalid chain configuration or default query")
    check_scope(config["name"], config["kind"])
    directory = Path(config["watermark_dir"])
    if not directory.is_absolute() or not directory.is_dir():
        raise ValueError("watermark directory must be an existing absolute directory")
    return config


def check_scope(name, kind):
    check_query(name, kind)
    if ".".join(name.split(".")[-2:]) != "pay.mo":
        raise ValueError("this demo only supports pay.mo")


class RoleDemo:
    def __init__(self, config, *, transport=loopback_lookup, updater=None):
        self.config = config
        self.transport = transport
        self.updater = updater
        self.providers = config["providers"]
        self.chain = config["chain_config"]
        self.direct = self.chain.get("profile") == DIRECT_PROFILE
        if "profile" in self.chain and not self.direct:
            raise ValueError("unsupported demo authority profile")
        if self.direct and (updater is not None or self.chain["rules"] != DIRECT_RULES):
            raise ValueError("the direct regtest replay uses the pinned rules and read-only roles")
        self.ns_cache = NSCache()
        self.watermarks = SnapshotWatermarks(Path(config["watermark_dir"]) / "role-demo-watermarks.sqlite")
        # The demonstration deliberately freezes both clocks at its fixture UTC;
        # this is not a production clock, live chain selection or age policy.
        self.online_policy = OnlinePolicy(clock=lambda: 0,
            utc=lambda: (self.config["time_low"], self.config["time_high"]), max_view_age=30,
            max_utc_width=config["time_high"] - config["time_low"], clock_slack=0)
        view, root = self.chain["view"], self.chain["root_outpoint"]
        self.binding = ViewBinding(self.chain["chain"], root["txid"], root["vout"], self.chain["rules"],
                                   view["target"], view["height"])
        self.online_policy.approve(self.binding)
        self.wasm = SimpleNamespace(manifest=self.chain["manifest"], manifest_sha256=self.chain["manifest_sha256"])
        self.client = YnsClient(self.wasm, send=self._send, allowed_origins=list(self.providers), ns_cache=self.ns_cache,
                                watermarks=self.watermarks, cache_policy=CachePolicy(30, 5, 30),
                                online_policy=self.online_policy)

    def _send(self, origin, question):
        return self.transport(self.providers[origin], question)

    def state(self):
        view = self.chain["view"]
        holder_actions = ["inspect"]
        if self.updater is not None:
            holder_actions += ["preview", "confirm", "reconcile", "operations", "inspect_operation", "cancel"]
        update_boundary = ("regtest test-key update enabled; not a production wallet"
                           if self.updater is not None else
                           "read-only; signing, updates and mirror reconciliation unavailable")
        mode = "local_direct_regtest" if self.direct else "local_fixed_slot_regtest"
        return {"schema": SCHEMA, "mode": mode, "view": {"height": view["height"],
                "target": view["target"], "root_outpoint": self.chain["root_outpoint"],
                "time_low": self.config["time_low"], "time_high": self.config["time_high"]},
                "default_query": {"name": self.config["name"], "kind": self.config["kind"]},
                "providers": list(self.providers), "provider_endpoints": dict(self.providers),
                "capabilities": {"visitor": ["resolve"], "holder": holder_actions, "root": ["verify"],
                                 "server": ["inspect"]},
                "limitations": ["fixed caller-approved view and frozen simulated time; not live chain selection or clock",
                                "signed answer cache uses fixed simulated view and time",
                                update_boundary,
                                "local role labels do not enforce access control"]}

    def _authority(self, origin, *, ns_cache=None):
        return fixed_slot_bootstrap(self.chain, "pay.mo", self._send, origin,
                                    ns_cache=ns_cache if ns_cache is not None else NSCache())

    def _inspect_direct(self, role, origin):
        name, kind = self.config["name"], self.config["kind"]
        if role == "server":
            client = YnsClient(self.wasm, send=self._send, allowed_origins=[origin], ns_cache=NSCache(),
                               watermarks=self.watermarks, cache_policy=CachePolicy(0, 0, 0),
                               online_policy=self.online_policy)
            answer = client.resolve({"name": name, "kind": kind, "compare_sources": True}, chain_config=self.chain)
            route = next(iter(answer["sources"]), {})
            return {"status": "verified" if answer["status"] in ("record", "record_absent") else answer["status"],
                    "provider": origin, "route_response_bytes": route.get("bytes"), "answer": answer}

        result, size = direct_route(self.wasm, self.chain, name, kind, self._send, origin)
        common = {"provider": origin, "target": result["target"], "height": result["height"],
                  "route_response_bytes": size}
        status = result["status"]
        if status in ("expired", "unsupported"):
            return {**common, "status": status}
        if status == "signed" and authority_binding(direct_signed_authority(result)) != self.binding:
            raise ValueError("signed route authority differs from approved view")
        parent = result["parent_lease"]["lease_outpoint"]
        if role == "root":
            return {**common, "status": "verified", "root_outpoint": self.chain["root_outpoint"],
                    "parent_outpoint": parent,
                    "scope": "parent and child Lease lineage and delegation verified against selected view"}
        lease = result["lease"]
        point = lease["lease_outpoint"]
        return {**common, "status": "verified", "domain": "pay.mo",
                "control_outpoint": f"{point['txid']}:{point['vout']}", "owner_hash160": lease["owner_hash"],
                "zone_root": lease["zone_root"], "effective_expiry_height": result["effective_expiry_height"],
                "zone_mode": "signed" if status == "signed" else "onchain"}

    def apply(self, request):
        if type(request) is not dict:
            raise ValueError("expected an action object")
        role, action = request.get("role"), request.get("action")
        if role == "holder" and action in ("preview", "confirm", "reconcile", "operations", "inspect_operation", "cancel"):
            if self.updater is None:
                raise ValueError("test-key updates are not enabled")
            if action == "preview" and set(request) == {"role", "action", "value"}:
                return self.updater.preview(request["value"])
            if action == "confirm" and set(request) == {"role", "action", "publication_id"}:
                return self.updater.confirm(request["publication_id"])
            if action == "reconcile" and set(request) == {"role", "action"}:
                return self.updater.reconcile()
            if action == "operations" and not set(request) - {"role", "action", "cursor", "limit"}:
                return self.updater.list_operations(cursor=request.get("cursor"), limit=request.get("limit", 20))
            if action == "inspect_operation" and set(request) == {"role", "action", "publication_id"}:
                return self.updater.inspect_operation(request["publication_id"])
            if action == "cancel" and set(request) == {"role", "action", "publication_id"}:
                return self.updater.cancel(request["publication_id"])
            raise ValueError("unexpected update action fields")
        if (role, action) == ("visitor", "resolve"):
            if set(request) - {"role", "action", "name", "kind", "compare_sources", "refresh"}:
                raise ValueError("unexpected query field")
            query = {"name": request.get("name", self.config["name"]), "kind": request.get("kind", self.config["kind"]),
                     "compare_sources": request.get("compare_sources", False)}
            if "refresh" in request:
                query["refresh"] = request["refresh"]
            check_scope(query["name"], query["kind"])
            return self.client.resolve(query, chain_config=self.chain)
        if (role, action) not in (("holder", "inspect"), ("root", "verify"), ("server", "inspect")):
            raise ValueError("unsupported role action")
        if set(request) - {"role", "action", "provider"}:
            raise ValueError("unexpected action field")
        origin = request.get("provider", next(iter(self.providers)))
        if origin not in self.providers:
            raise ValueError("unknown configured provider")
        try:
            if self.direct:
                return self._inspect_direct(role, origin)
            # The exact route and YNSINDEX opening are verified once for this
            # provider. Reuse both for server record inspection.
            route_cache = NSCache()
            head, _, size = self._authority(origin, ns_cache=route_cache)
            if role == "root":
                return {"status": "verified", "provider": origin, "root_outpoint": head.context["namespace_root"],
                        "target": head.target, "height": head.height, "route_response_bytes": size,
                        "scope": "configured Root output and rooted current Lease lineage verified against selected view"}
            if role == "holder":
                return {"status": "verified", "provider": origin, "domain": head.domain,
                        "control_outpoint": head.control_outpoint, "owner_hash160": head.owner_hash160,
                        "zone_root": head.zone_root, "effective_expiry_height": head.effective_expiry_height,
                        "target": head.target, "height": head.height,
                        "zone_mode": "signed" if head.policy_value is not None else "onchain"}
            one = YnsClient(self.wasm, send=self._send, allowed_origins=[origin], ns_cache=route_cache,
                            watermarks=self.watermarks, cache_policy=CachePolicy(0, 0, 0),
                            online_policy=self.online_policy)
            answer = one.resolve({"name": self.config["name"], "kind": self.config["kind"],
                                         "compare_sources": True}, authority=head)
            return {"status": "verified" if answer["status"] in ("record", "record_absent") else answer["status"],
                    "provider": origin, "route_response_bytes": size, "answer": answer}
        except ERRORS as error:
            return {"status": "evidence_unavailable", "provider": origin, "reason": str(error)[:256]}


def serve(demo, port, *, page=None):
    class Handler(BaseHTTPRequestHandler):
        # Bound a stalled loopback request so closing the fixture can finish.
        timeout = 5

        def log_message(self, *_):
            pass

        def reply(self, status, value, content_type="application/json; charset=utf-8"):
            body = (json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode() if content_type.startswith("application/json")
                    else value)
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                return self.reply(403, {"error": "loopback host only"})
            if self.path == "/api/state":
                self.reply(200, demo.state())
            elif self.path == "/auction.html" and page is not None:
                self.reply(200, Path(__file__).with_name("auction.html").read_bytes(), "text/html; charset=utf-8")
            elif urlsplit(self.path).path == "/" and page is not None:
                self.reply(200, Path(page).read_bytes(), "text/html; charset=utf-8")
            else:
                self.reply(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/api/action":
                return self.reply(404, {"error": "not found"})
            host = self.headers.get("Host")
            if host != f"127.0.0.1:{self.server.server_port}" or self.headers.get("Origin") != f"http://{host}":
                return self.reply(403, {"error": "same-origin loopback requests only"})
            if self.headers.get_content_type() != "application/json":
                return self.reply(415, {"error": "expected application/json"})
            try:
                size = int(self.headers.get("Content-Length", ""))
                if not 0 < size <= 8192:
                    raise ValueError("invalid request size")
                body = self.rfile.read(size)
                if len(body) != size:
                    raise ValueError("incomplete request body")
                result = demo.apply(json.loads(body))
            except PreviewStale as error:
                return self.reply(409, {"status": "preview_stale", "error": str(error)[:256]})
            except (ValueError, TypeError, KeyError, UnicodeError) as error:
                return self.reply(400, {"error": str(error)[:256]})
            except ERRORS as error:
                return self.reply(503, {"error": str(error)[:256]})
            self.reply(200, result)

    return HTTPServer(("127.0.0.1", port), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--config-sha256", required=True)
    parser.add_argument("--port", type=int, default=8769)
    parser.add_argument("--page", type=Path, default=Path(__file__).with_name("role_demo.html"))
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("port must be in 0..65535")
    demo = RoleDemo(load_config(args.config, args.config_sha256))
    with serve(demo, args.port, page=args.page) as server:
        print(f"http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
