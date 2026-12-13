#!/usr/bin/env python3
"""Serve a read-only replay of a pinned direct-namespace regtest export.

This uses a previously acquired view and fixed simulated UTC, not a running
node or wall clock. Signing is performed only while preparing public regtest
fixtures; interactive signing and publication are not supported.
"""

import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "fourthgraph" / "paired_auction")]

from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES, direct_signed_authority, direct_verify
from bsv_offchain_resolution import prove_record, sign_records
from bsv_zone_io import decode, json_bytes, read_bounded, save_atomic
from role_demo_backend import SCHEMA, RoleDemo, load_config, serve
from role_demo_regtest import ORIGINS, _host, _interrupt, _key, _submit
from yns_offchain_wire import compressed_public_key, public_key_hash160, sign_authorization

ENV = ("YNS_DIRECT_SIGNED_DELEGATION_DIR", "YNS_DIRECT_SIGNED_DELEGATION_VIEW_SHA256",
       "YNS_DIRECT_FOURTHGRAPH", "YNS_DIRECT_ZONE_MANIFEST", "YNS_DIRECT_ZONE_MANIFEST_SHA256",
       "YNS_OVERLAY_PACKAGE_DIR")
QUERY = {"name": "api.pay.mo", "kind": "A"}
APEX = "pay.mo"
PACKER = ROOT / "research" / "replay_direct_delegation.py"


def view_prefix(view, phase):
    selected = view["views"][phase]
    checkpoint = view["checkpoint"]
    headers = view["headers"][:selected["height"] - checkpoint["height"]]
    hashes = [sha256(sha256(bytes.fromhex(header)).digest()).digest()[::-1].hex() for header in headers]
    if not hashes or hashes[-1] != selected["target"]:
        raise ValueError("selected view target differs from its header prefix")
    counts = {block_hash: view["transaction_counts"][block_hash] for block_hash in hashes}
    return {"checkpoint": checkpoint, "headers": headers, "transaction_counts": counts, **selected}


def pack_phase(fixture, digest, checkout, phase, admission):
    view_bytes = read_bounded(fixture / "view.json", 1024 * 1024)
    if sha256(view_bytes).hexdigest() != digest:
        raise ValueError("approved view digest mismatch")
    view = decode(view_bytes)
    packed = subprocess.run(
        [sys.executable, str(PACKER), "pack", "--phase", phase, "--checkout", checkout,
         "--evidence", str(fixture / "evidence.json"), "--approved-view", str(fixture / "view.json"),
         "--view-sha256", digest, "--admission-out", str(admission)],
        check=True, stdout=subprocess.PIPE, timeout=90)
    chain = {"profile": DIRECT_PROFILE, "chain": view["genesis"], "rules": DIRECT_RULES,
             "root_outpoint": view["root_outpoint"], "view": view_prefix(view, phase)}
    return chain, json.loads(packed.stdout)


def fixture_archive(wasm, authority, sequence, value, *, owner):
    records = [{"key": {"relative": "api", "kind": "A"}, "value": value}]
    authorization = sign_authorization(authority.policy_value, authority.context, owner)
    snapshot = sign_records(wasm, APEX, authority.policy_value, authorization, records,
                            sequence=sequence, not_before=1001, not_after=1020,
                            ttl=15, agent_key=_key(14))
    return {"authorization": authorization, "snapshot": snapshot, "records": records}


def fixture_packet(wasm, authority, sequence, value, *, owner):
    archive = fixture_archive(wasm, authority, sequence, value, owner=owner)
    records = archive.pop("records")
    return {**archive, "proof": prove_record(wasm, APEX, QUERY["name"], QUERY["kind"], records)}


def reload_host(process, directory, config):
    log_path = directory / "host.stdout"
    start = log_path.stat().st_size
    save_atomic((directory / "provider.json").resolve(), json_bytes(config))
    process.send_signal(signal.SIGHUP)
    deadline = monotonic() + 30
    while process.poll() is None and monotonic() < deadline:
        with log_path.open("rb") as log:
            log.seek(start)
            tail = log.read()
        for line in tail.split(b"\n")[:-1]:
            event = json.loads(line)
            if event.get("status") in {"view_activated", "view_rejected"}:
                if (event["status"], event["target"]) != ("view_activated", config["view"]["target"]):
                    raise RuntimeError(f"Overlay view switch rejected: {event}")
                return
        sleep(0.05)
    raise RuntimeError("Overlay did not activate the selected view")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("current", "child_transfer", "expiry"), default="current")
    parser.add_argument("--port", type=int, default=8769)
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("port must be in 0..65535")
    missing = [name for name in ENV if not os.getenv(name)]
    if missing:
        parser.error("missing environment variables: " + ", ".join(missing))
    fixture, digest, checkout, manifest, manifest_digest, _ = (os.environ[name] for name in ENV)
    fixture = Path(fixture).resolve(strict=True)
    checkout = str(Path(checkout).resolve(strict=True))
    manifest = str(Path(manifest).resolve(strict=True))
    wasm = SimpleNamespace(manifest=Path(manifest), manifest_sha256=manifest_digest)

    with TemporaryDirectory(prefix="yns-direct-role-") as directory, ExitStack() as stack:
        previous_sigterm = signal.signal(signal.SIGTERM, _interrupt)
        stack.callback(signal.signal, signal.SIGTERM, previous_sigterm)
        work = Path(directory)
        admission_phase = "child_transfer" if args.phase == "expiry" else args.phase
        chains, payloads, admissions = {}, {}, {}
        for phase in dict.fromkeys((admission_phase, args.phase)):
            admission = work / (phase + ".beef")
            chains[phase], payloads[phase] = pack_phase(fixture, digest, checkout, phase, admission)
            admissions[phase] = admission

        owner = _key(12 if admission_phase == "current" else 13)
        result = direct_verify(wasm, chains[admission_phase] | {"fourthgraph": checkout},
                               QUERY["name"], QUERY["kind"], payloads[admission_phase])
        if result["status"] != "signed":
            raise ValueError("fixture does not prove a signed child authority")
        authority = direct_signed_authority(result)
        if authority.owner_hash160 != public_key_hash160(compressed_public_key(owner)):
            raise ValueError("fixture holder does not match the public regtest key")
        if args.phase == "expiry":
            expired = direct_verify(wasm, chains["expiry"] | {"fourthgraph": checkout},
                                    QUERY["name"], QUERY["kind"], payloads["expiry"])
            if expired["status"] != "expired":
                raise ValueError("selected expiry proof did not verify as expired")

        first = fixture_packet(wasm, authority, 1,
                               "192.0.2.48" if admission_phase == "current" else "192.0.2.50", owner=owner)
        newer = (fixture_packet(wasm, authority, 2, "192.0.2.49", owner=owner)
                 if admission_phase == "current" else first)

        def provider(phase, signed):
            return chains[phase] | {"domain": "mo", **QUERY, "payload": payloads[phase], "signed_record": signed}

        endpoints = {}
        for index, origin in enumerate(ORIGINS):
            path = work / f"provider-{index + 1}"
            signed = first if index == 0 else newer
            process, endpoint = _host(stack, path, provider(admission_phase, signed))
            point = payloads[admission_phase]["delegation"]["child"]["lease_outpoint"]
            _submit(endpoint, admissions[admission_phase].read_bytes().hex(), point["vout"])
            if args.phase == "expiry":
                reload_host(process, path, provider("expiry", signed))
            endpoints[origin] = endpoint

        watermarks = work / "watermarks"
        watermarks.mkdir()
        config = {"schema": SCHEMA, "chain_config": chains[args.phase] | {
            "fourthgraph": checkout, "manifest": manifest, "manifest_sha256": manifest_digest},
            "providers": endpoints, "time_low": 1004, "time_high": 1004, **QUERY,
            "watermark_dir": str(watermarks)}
        raw = json_bytes(config)
        config_path = work / "demo.json"
        config_path.write_bytes(raw)
        demo = RoleDemo(load_config(config_path, sha256(raw).hexdigest()))
        for origin in ORIGINS:
            check = demo.apply({"role": "root", "action": "verify", "provider": origin})
            expected = "expired" if args.phase == "expiry" else "verified"
            if check["status"] != expected:
                raise ValueError(f"provider route verification failed: {origin}: {check}")
        with serve(demo, args.port, page=HERE / "role_demo.html") as server:
            try:
                print(f"Archived regtest replay ({args.phase}), fixed simulated UTC 1004; read-only, no live node.\n"
                      f"http://127.0.0.1:{server.server_port}", flush=True)
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
