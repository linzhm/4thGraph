#!/usr/bin/env python3
"""Recover a managed direct Overlay route from independently verifiable peer evidence."""

from argparse import ArgumentParser
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import re
import sqlite3
from time import sleep

from bsv_direct_lookup import DIRECT_PROFILE
from bsv_ordinary_overlay_route import verify_ordinary_route
from bsv_overlay_node_approval import read_overlay_approval
from bsv_signed_overlay_backend import MAX_CONFIG_BYTES, SignedOverlayBackend
from bsv_signed_overlay_client import ERRORS, _one, _question, operator_overlay_lookup, reconcile
from bsv_signed_zone_discovery import configured_origins
from bsv_zone_io import decode, json_bytes, read_bounded, save_atomic


_VIEW_FIELDS = {"checkpoint", "headers", "transaction_counts", "target", "height"}


def recover_direct_overlay(config_path, stage_path, approved_view, *, send, origins, approval_generation=None,
                           checkout=None, wasm=None):
    """Prepare a managed route for one local view via the existing BRC-24 service.

    The caller supplies the independently approved view and configured lookup
    transports. This writes a staging file and leaves activation to the host,
    which fences admission on its own approval file.
    """
    path, stage = Path(config_path).resolve(strict=True), Path(stage_path).absolute()
    if stage.resolve() == path:
        raise ValueError("the recovery stage must be separate from the active configuration")
    raw = read_bounded(path, MAX_CONFIG_BYTES)
    active = decode(raw)
    if type(active) is not dict or active.get("profile") != DIRECT_PROFILE or "signed_record" in active:
        raise ValueError("recovery requires an ordinary or managed signed direct Overlay")
    managed_zone = "zone_store" in active
    if not managed_zone and "delegation" in active["payload"]:
        raise ValueError("a delegated direct route requires a managed Zone store")
    if type(approved_view) is not dict or approved_view.keys() != _VIEW_FIELDS:
        raise ValueError("expected a locally approved direct view")
    if approval_generation is not None and (type(approval_generation) is not str or
                                            not re.fullmatch(r"[0-9a-f]{32}", approval_generation)):
        raise ValueError("invalid live node approval generation")
    view = deepcopy(approved_view)
    origins = configured_origins(origins)
    target, height = view["target"], view["height"]
    result = {"target": target, "height": height, "attempts": []}
    if active["view"] == view:
        return {"status": "already_active", **result}

    question = _question(active["domain"], target, height, "route",
                         authority_profile=DIRECT_PROFILE, name=active["name"], kind=active["kind"])
    for route_origin in origins:
        try:
            reply = send(route_origin, question)
            candidate = {**active, "view": view, "payload": _one(reply)}
            if managed_zone:
                backend = SignedOverlayBackend(candidate, path.parent)
                outpoint = backend.authority.context["outpoint"]
            else:
                outpoint = verify_ordinary_route(candidate, checkout=checkout, wasm=wasm)
            _one(reply, outpoint)
        except ERRORS as error:
            result["attempts"].append({"origin": route_origin, "operation": "route", "reason": str(error)[:256]})
            continue
        result["route"] = {"origin": route_origin, "response_bytes": reply.get("responseBytes")}
        break
    else:
        return {"status": "evidence_unavailable", **result}

    result["outpoint"] = outpoint
    if managed_zone:
        inventory = backend.run("inventory", {})
        if inventory["status"] != "ready":
            for origin in (route_origin, *(item for item in origins if item != route_origin)):
                try:
                    sync = reconcile(backend, send, origin)
                    inventory = backend.run("inventory", {})
                except ERRORS as error:
                    result["attempts"].append({"origin": origin, "operation": "archive", "reason": str(error)[:256]})
                    continue
                if inventory["status"] == "ready":
                    result["archive"] = {"origin": origin, **sync}
                    break
                result["attempts"].append({"origin": origin, "operation": "archive", "reason": sync["status"]})
            else:
                return {"status": "evidence_unavailable", **result}

        result["sequence"] = inventory["reference"]["sequence"]
    if read_bounded(path, MAX_CONFIG_BYTES) != raw:
        return {"status": "baseline_changed", **result}

    encoded = json_bytes(candidate)
    if len(encoded) > MAX_CONFIG_BYTES:
        raise ValueError("verified route exceeds the local Overlay configuration limit")
    staged = {"baseline_sha256": sha256(raw).hexdigest(), "config": candidate}
    if approval_generation is not None:
        staged["approval_generation"] = approval_generation
    save_atomic(stage, json_bytes(staged))
    return {"status": "staged", **result}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="committed local Overlay provider JSON")
    parser.add_argument("stage", type=Path, help="operator-owned stage watched by the local Overlay")
    parser.add_argument("approved_view", type=Path, help="independently approved local view JSON")
    parser.add_argument("sources", type=Path, help="local JSON map of proof origins to approved Overlay transports")
    parser.add_argument("--interval", type=float, help="supervised polling interval in seconds")
    args = parser.parse_args()
    if args.interval is not None and not 0.25 <= args.interval <= 600:
        parser.error("polling interval must be between 0.25 and 600 seconds")
    if args.stage.resolve() in {path.resolve() for path in (args.config, args.approved_view, args.sources)}:
        parser.error("recovery stage must have its own path")
    source_path = args.sources.resolve(strict=True)
    sources = decode(read_bounded(source_path, 16 * 1024))
    send = operator_overlay_lookup(sources, directory=source_path.parent)

    last = None
    while True:
        try:
            view, generation = read_overlay_approval(args.approved_view)
            result = recover_direct_overlay(args.config, args.stage, view, send=send, origins=sources,
                                            approval_generation=generation)
        except (*ERRORS, sqlite3.Error) as error:
            if args.interval is None:
                raise
            result = {"status": "recovery_unavailable", "reason": str(error)[:256]}
        if result != last:
            print(json_bytes(result).decode("ascii"), flush=True)
            last = result
        if args.interval is None:
            return
        sleep(args.interval)


if __name__ == "__main__":
    main()
