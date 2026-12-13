#!/usr/bin/env python3
"""Interactive holder transfer or renewal on an isolated BSV regtest node.

Commands and responses are newline-delimited JSON on stdin/stdout. This is a
test driver, not a wallet, a remote signing protocol, or a production service.
The test node and its state are deleted when this process exits.
"""

from argparse import ArgumentParser
from contextlib import ExitStack
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "fourthgraph" / "paired_auction")]

from bsv_offchain_resolution import check_archive
from bsv_signed_overlay_client import loopback_lookup
from bsv_signed_overlay_backend import SignedOverlayBackend
from bsv_signed_zone_discovery import format_ynsindex
from role_demo_backend import RoleDemo
from role_demo_regtest import (NAMESPACE_ENV, NOW, ORIGINS, _host, _key, _policy,
                               _interrupt, _provider_config, _publish_snapshot, _submit)
from zone_regtest import CHILD_BIDDER_SCALAR, run


# The fixture has three configured providers. A lookup has at most a bootstrap
# pass and two record/discovery passes; this allows slack without an unbounded
# per-action transcript. It does not limit the underlying SDK's response bytes.
MAX_ACTION_REQUESTS = 32


class FixtureStopped(Exception):
    """The operator stopped the temporary fixture before its next signature."""


def _emit(event):
    print(json.dumps(event, ensure_ascii=True, separators=(",", ":")), flush=True)


def _read():
    raw = sys.stdin.buffer.readline(8193)
    if not raw:
        raise FixtureStopped("input closed")
    if len(raw) > 8192 or not raw.endswith(b"\n"):
        raise ValueError("expected one bounded JSON command per line")
    value = json.loads(raw)
    if type(value) is not dict:
        raise ValueError("expected a command object")
    return value


def _approve(operation, details):
    """Require an explicit approval of the exact publicly displayed candidate."""
    _emit({"event": "candidate", "operation": operation, "candidate": details,
           "notice": "public regtest keys; approval signs this exact candidate only"})
    while True:
        command = _read()
        if command == {"role": "holder", "action": "decline"} or command == {"action": "stop"}:
            raise FixtureStopped("candidate declined before signing")
        if command == {"role": "holder", "action": "approve", "candidate_id": details["candidate_id"]}:
            _emit({"event": "approved", "operation": operation, "candidate_id": details["candidate_id"]})
            return details["candidate_id"]
        _emit({"event": "rejected", "reason": "approve the displayed candidate id or decline"})


class _ActionTraffic:
    """Count all attempts, but retain byte rows only for successful responses."""
    def __init__(self, providers, *, lookup=loopback_lookup):
        self.origins = {address: origin for origin, address in providers.items()}
        self.lookup = lookup
        self.attempts = 0
        self.rows = []

    def reset(self):
        self.attempts = 0
        self.rows.clear()

    def __call__(self, address, question):
        if self.attempts >= MAX_ACTION_REQUESTS:
            raise ValueError("per-action lookup count exceeds the fixture limit")
        self.attempts += 1
        response = self.lookup(address, question)
        self.rows.append({"origin": self.origins[address], "service": question["service"],
                          "operation": question["query"].get("operation"),
                          "request_bytes": response["requestBytes"],
                          "response_bytes": response["responseBytes"]})
        return response


def _stage_loop(demo, phase, authority, traffic, processes, *, republish=None, child_expiry_height=None):
    next_action = {"before_child_transfer": "transfer",
                   "after_child_transfer": "update_policy",
                   "before_child_renewal": "renew"}.get(phase)
    lease_expiry = ({"lease_expiry_height": child_expiry_height} if child_expiry_height is not None else {})
    _emit({"event": "view", "phase": phase, "state": demo.state(),
           "control_outpoint": authority.control_outpoint, "owner_hash160": authority.owner_hash160,
           "zone_root": authority.zone_root, "effective_expiry_height": authority.effective_expiry_height,
           "provider_pids": {origin: process.pid for origin, process in processes.items()},
           "next_holder_action": next_action or ("republish" if republish is not None else None), **lease_expiry,
           "notice": "fixed regtest view and simulated UTC; not a live clock or wallet"})
    while True:
        command = _read()
        if command == {"action": "stop"}:
            raise FixtureStopped("operator stopped fixture")
        if next_action and command == {"role": "holder", "action": next_action}:
            _emit({"event": "requested", "operation": next_action})
            return
        if republish is not None and command == {"role": "holder", "action": "republish"}:
            republish()
            republish = None
            _emit({"event": "published", "phase": phase, "target": authority.target,
                   "control_outpoint": authority.control_outpoint, "providers": list(processes)})
            continue
        traffic.reset()
        try:
            try:
                result = demo.apply(command)
            except (ValueError, TypeError, KeyError, OSError) as error:
                event = {"event": "result", "status": "error", "reason": str(error)[:256]}
            else:
                event = {"event": "result", "result": result}
        finally:
            rows = [dict(item) for item in traffic.rows]
            traffic.reset()
        event["traffic"] = rows
        _emit(event)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", type=Path, required=True)
    parser.add_argument("--native", type=Path, required=True)
    parser.add_argument("--zone-manifest", type=Path, required=True)
    parser.add_argument("--zone-manifest-sha256", required=True)
    parser.add_argument("--flow", choices=("transfer", "renew"), default="transfer")
    args = parser.parse_args()
    missing = [name for name in (*NAMESPACE_ENV, "YNS_OVERLAY_PACKAGE_DIR") if not os.environ.get(name)]
    if missing:
        parser.error("missing approved fixture environment: " + ", ".join(missing))
    checkout, binary, manifest = (item.resolve(strict=True) for item in
                                  (args.fourthgraph, args.native, args.zone_manifest))
    if sha256(manifest.read_bytes()).hexdigest() != args.zone_manifest_sha256:
        parser.error("Zone WASM manifest digest mismatch")
    wasm = SimpleNamespace(manifest=manifest, manifest_sha256=args.zone_manifest_sha256)
    old_owner, buyer, old_agent, new_agent = map(_key, (CHILD_BIDDER_SCALAR, 27, 35, 36))
    retained = {}
    stage_number = 0
    _emit({"event": "started", "mode": "isolated-regtest", "flow": args.flow, "wallet": "public fixture keys only",
           "recovery": "temporary state is deleted on exit; interrupted broadcast outcome can be unknown"})
    previous_handler = signal.signal(signal.SIGTERM, _interrupt)
    try:
        with TemporaryDirectory(prefix="yns-holder-transition-") as name:
            work = Path(name).resolve()
            _emit({"event": "fixture", "directory": str(work)})
            node = work / "node"
            node.mkdir()

            def observe(phase, snapshot, _observed_ns):
                nonlocal stage_number
                stage_number += 1
                stage = work / f"phase-{stage_number}"
                stage.mkdir()
                base = _provider_config(snapshot, checkout, wasm)
                with ExitStack() as stack:
                    providers, services, processes = {}, [], {}
                    for index, origin in enumerate(ORIGINS):
                        directory = stage / f"provider-{index}"
                        config = base | {"store": "provider.sqlite"}
                        process, address = _host(stack, directory, config)
                        service = SignedOverlayBackend(config, directory)
                        _submit(address, config["route"]["child"]["beef"],
                                service.authority.context["outpoint"]["vout"])
                        providers[origin] = address
                        processes[origin] = process
                        services.append(service)
                    republish = None
                    if phase in ("before_child_transfer", "before_child_renewal"):
                        _publish_snapshot(stage, wasm, services, old_owner, old_agent)
                        retained["archive"] = deepcopy(services[0]._current()[2])
                        retained["authority"] = services[0].authority
                    elif phase in ("after_child_transfer", "after_child_renewal"):
                        previous = retained["authority"]
                        check_archive(wasm, previous, **retained["archive"], **NOW)
                        failure = ("authorization signer is not the authenticated holder"
                                   if phase == "after_child_transfer" else
                                   "authorization does not match the authenticated policy and control outpoint")
                        try:
                            check_archive(wasm, services[0].authority, **retained["archive"], **NOW)
                        except ValueError as error:
                            if str(error) != failure:
                                raise
                            _emit({"event": "boundary", "phase": phase,
                                   "old_authorization": "rejected", "new_archive": "unavailable",
                                   "verified_at_previous_target": previous.target})
                        else:
                            raise RuntimeError("previous authorization unexpectedly accepted on successor")
                        if phase == "after_child_renewal":
                            def republish():
                                _publish_snapshot(stage, wasm, services, old_owner, old_agent)
                    elif phase == "after_child_policy_update":
                        _publish_snapshot(stage, wasm, services, buyer, new_agent)
                    else:
                        raise RuntimeError("unexpected fixture phase")
                    config = {"schema": "yns.role-demo/1", "chain_config": base["chain_config"],
                              "providers": providers, **NOW, "name": "api.pay.mo", "kind": "A",
                              "watermark_dir": str(stage)}
                    traffic = _ActionTraffic(providers)
                    _stage_loop(RoleDemo(config, transport=traffic), phase, services[0].authority, traffic, processes,
                                republish=republish, child_expiry_height=snapshot.get("child_expiry_height"))

            run(checkout, binary, node, child_policy=_policy(old_agent),
                child_successor_policy=_policy(new_agent) if args.flow == "transfer" else None,
                child_renewal=args.flow == "renew",
                child_index=format_ynsindex(ORIGINS[:2]), child_bid=True, on_view=observe,
                approve_child_transition=_approve, on_node_name=lambda name: _emit({"event": "node", "name": name}))
    except FixtureStopped as error:
        _emit({"event": "stopped", "reason": str(error), "cleanup": "temporary node and services removed"})
    except KeyboardInterrupt:
        _emit({"event": "stopped", "reason": "interrupted", "cleanup": "attempted; inspect node and services",
               "outcome": "unknown if interrupted during broadcast; temporary fixture is not recoverable"})
    except Exception as error:
        _emit({"event": "failed", "reason": str(error)[:256],
               "outcome": "unknown if broadcast was attempted; temporary fixture is not recoverable"})
        raise
    finally:
        signal.signal(signal.SIGTERM, previous_handler)


if __name__ == "__main__":
    main()
