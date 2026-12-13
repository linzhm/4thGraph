#!/usr/bin/env python3
"""Run four-role demo on an isolated, live BSV regtest fixture.

The public keys, epoch and namespace rules here are test fixtures only.  The
chain and Overlay services stay alive while this process runs, but the chosen
chain view and UTC interval do not advance. Default is read-only; the explicit
--enable-test-updates flag enables a local test-key signed Zone workflow.
This does not create a remote publication API. An optional bounded worker
restart keeps this fixture only while the runner is alive. Stop with Ctrl-C.
"""

import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import socket
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
from urllib.request import Request, urlopen

from cryptography.hazmat.primitives.asymmetric import ec

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "fourthgraph" / "paired_auction")]

from bsv_signed_overlay_backend import SignedOverlayBackend
from bsv_signed_zone_discovery import INDEX_KEY, format_ynsindex
from bsv_zone_io import json_bytes, wasm_state
from yns_offchain_signer import SnapshotSigner
from yns_offchain_wire import compressed_public_key, make_policy, sign_authorization
from zone_regtest import CHILD_BIDDER_SCALAR, run


ORIGINS = ("https://old.yns.test", "https://new.yns.test", "https://mirror.yns.test")
NOW = {"time_low": 1004, "time_high": 1004}
NAMESPACE_ENV = ("YNS_NAMESPACE_PAIR_MANIFEST", "YNS_NAMESPACE_PAIR_SHA256",
                 "YNS_NAMESPACE_LEASE_MANIFEST", "YNS_NAMESPACE_LEASE_SHA256")


class DemoStopped(Exception):
    """The operator finished the interactive phase; do not advance the fixture."""


def _key(scalar):
    return ec.derive_private_key(scalar, ec.SECP256K1())


def _interrupt(_signal, _frame):
    raise KeyboardInterrupt


def _policy(agent):
    return make_policy(agent_pubkey=compressed_public_key(agent), not_before=1000,
                       policy_not_after=1050, max_record_lifetime=30,
                       max_advertised_ttl=20, record_types=["A"])


def _available_port():
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        return reservation.getsockname()[1]


def _stop(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _host(stack, directory, config):
    directory.mkdir()
    config_path = directory / "provider.json"
    config_path.write_bytes(json_bytes(config))
    port = _available_port()
    stdout = stack.enter_context((directory / "host.stdout").open("wb"))
    stderr_path = directory / "host.stderr"
    stderr = stack.enter_context(stderr_path.open("wb"))
    process = subprocess.Popen(["node", str(HERE / "overlay" / "host.mjs"), sys.executable,
                                str(config_path), str(directory / "overlay.sqlite"), str(port)],
                               stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                               env=dict(os.environ, YNS_OVERLAY_REPLICA_ORIGIN=ORIGINS[2]))
    stack.callback(_stop, process)
    deadline = monotonic() + 30
    while monotonic() < deadline and process.poll() is None:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return process, f"http://127.0.0.1:{port}"
        except OSError:
            sleep(0.1)
    raise RuntimeError("Overlay host did not start: " + stderr_path.read_text(errors="replace")[-2000:])


def _submit(address, beef, vout):
    request = Request(address + "/submit", data=bytes.fromhex(beef), method="POST",
                      headers={"Content-Type": "application/octet-stream",
                               "X-Topics": '["tm_yns_lease_v1"]'})
    with urlopen(request, timeout=30) as response:
        accepted = json.load(response)["tm_yns_lease_v1"]["outputsToAdmit"]
    if accepted != [vout]:
        raise RuntimeError("Overlay did not admit the confirmed Lease output")


def _provider_config(snapshot, checkout, wasm):
    view = {field: snapshot[field] for field in ("checkpoint", "headers", "transaction_counts", "target", "height")}
    chain = {"fourthgraph": str(checkout), "manifest": str(wasm.manifest),
             "manifest_sha256": wasm.manifest_sha256, "view": view,
             "root_outpoint": snapshot["parent"]["root_outpoint"], "rules": snapshot["rules"],
             "chain": snapshot["chain_id"]}
    parent, child = snapshot["parent"], snapshot["child"]
    route = {role: {field: value for field, value in snapshot[role].items() if field != "records"}
             for role in ("parent", "child")}
    route["policy"] = wasm_state(wasm, "prove_leased_zone", name="pay.mo", kind="YNSOFFLINE",
                                  parent_records=parent["records"], child_records=child["records"])
    index = wasm_state(wasm, "prove_zone_record", records=child["records"], key=INDEX_KEY)
    return {"chain_config": chain, "route": route, "index_proof": index, **NOW}


def _publish_snapshot(work, wasm, services, owner, agent):
    head = services[0].authority
    records = [{"key": {"relative": "api", "kind": "A"}, "value": "192.0.2.57"}]
    certificate = sign_authorization(head.policy_value, head.context, owner)
    root = wasm_state(wasm, "zone_root", records=records)["zone"]
    signer = SnapshotSigner.create(work / "publisher.sqlite")
    snapshot = signer.prepare(head.policy_value, head.context, head.owner_hash160, certificate,
                              publication_id="01" * 16, zone_root=root,
                              not_before=1000, not_after=1010, ttl=8, agent_key=agent, **NOW)
    archive = {"authorization": certificate, "snapshot": snapshot, "records": records}
    for service in services:
        if service.run("import", {"archive": archive})["status"] != "accepted":
            raise RuntimeError("signed Zone archive was not accepted")

def _private_json(path, data):
    """Create a private sidecar once, without persisting any private key."""
    raw = json_bytes(data)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        output.write(raw)
    return sha256(raw).hexdigest()


def _sidecar(work, config_path, config_raw):
    provider_paths = [work / "provider-1" / "provider.json", work / "provider-2" / "provider.json"]
    sidecar = {"schema": "yns.role-regtest-update/1", "demo": str(config_path),
               "demo_sha256": sha256(config_raw).hexdigest(),
               "providers": [{"path": str(path), "sha256": sha256(path.read_bytes()).hexdigest()}
                             for path in provider_paths],
               "signer": str(work / "publisher.sqlite"), "outbox": str(work / "outbox.sqlite"),
               "lock": str(work / "update.lock"), "source": ORIGINS[1], "mirror": ORIGINS[2]}
    path = work / "regtest-update.json"
    return path, _private_json(path, sidecar)


def _read_pinned_json(path, digest):
    raw = Path(path).read_bytes()
    if len(raw) > 4 * 1024 * 1024 or sha256(raw).hexdigest() != digest:
        raise ValueError("regtest sidecar or provider digest mismatch")
    return json.loads(raw)


def _worker(sidecar_path, digest, port):
    """Start an opt-in backend in a separate process with local fixture dependencies."""
    from bsv_signed_overlay_client import loopback_lookup
    from role_demo_backend import RoleDemo, load_config, serve
    from role_demo_update import DemoZoneUpdater
    from yns_zone_outbox import ZoneOutbox

    path = Path(sidecar_path).resolve(strict=True)
    if (not path.is_file() or path.stat().st_uid != os.getuid() or stat.S_IMODE(path.stat().st_mode) != 0o600
            or stat.S_IMODE(path.parent.stat().st_mode) != 0o700):
        raise ValueError("regtest sidecar requires an owner-only file and directory")
    config = _read_pinned_json(path, digest)
    fields = {"schema", "demo", "demo_sha256", "providers", "signer", "outbox", "lock", "source", "mirror"}
    if (type(config) is not dict or set(config) != fields or config["schema"] != "yns.role-regtest-update/1"
            or (config["source"], config["mirror"]) != ORIGINS[1:]):
        raise ValueError("invalid isolated regtest sidecar")
    work = path.parent
    expected_paths = {"demo": work / "demo.json", "signer": work / "publisher.sqlite",
                      "outbox": work / "outbox.sqlite", "lock": work / "update.lock"}
    if any(Path(config[key]) != value for key, value in expected_paths.items()):
        raise ValueError("regtest sidecar paths must remain in its private directory")
    entries = config["providers"]
    if type(entries) is not list or len(entries) != 2:
        raise ValueError("expected source and mirror provider configurations")
    services, provider_configs = [], []
    for index, entry in zip((1, 2), entries, strict=True):
        expected = work / f"provider-{index}" / "provider.json"
        if type(entry) is not dict or set(entry) != {"path", "sha256"} or Path(entry["path"]) != expected:
            raise ValueError("invalid pinned provider path")
        provider = _read_pinned_json(expected, entry["sha256"])
        if provider.get("store") != "provider.sqlite":
            raise ValueError("provider store must be private to its fixture directory")
        provider_configs.append(provider)
        services.append(SignedOverlayBackend(provider, expected.parent))
    demo_config = load_config(config["demo"], config["demo_sha256"])
    if (any(provider["chain_config"] != demo_config["chain_config"] for provider in provider_configs)
            or any(service.view != demo_config["chain_config"]["view"] for service in services)
            or any(service.authority != services[0].authority for service in services)
            or any(demo_config[key] != value for key, value in NOW.items())):
        raise ValueError("source and mirror do not share the approved demo authority")
    endpoints = demo_config["providers"]
    source, mirror = services
    current = source._current()
    if current is None:
        raise ValueError("source has no verified initial signed archive")
    authorization = current[2]["authorization"]
    agent = _key(35)  # Public test fixture; never a production key.
    def send(origin, question):
        return loopback_lookup(endpoints[origin], question)
    updater = DemoZoneUpdater(source=source, mirror=mirror, source_origin=config["source"],
        mirror_origin=config["mirror"], send=send, wasm=source.wasm,
        signer=SnapshotSigner(config["signer"]), outbox=ZoneOutbox(config["outbox"]),
        lock_path=Path(config["lock"]), agent_key=agent, authorization=authorization, **NOW)
    demo = RoleDemo(demo_config, updater=updater)
    with serve(demo, port, page=HERE / "role_demo.html") as server:
        print(f"http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def _supervise_worker(stack, command, processes, *, restart_limit):
    """Keep an opted-in worker in the same fixture after abnormal exit."""
    current = {'process': subprocess.Popen(command)}
    stack.callback(lambda: _stop(current['process']))
    restarts, reported = 0, set()
    try:
        while True:
            code = current['process'].poll()
            if code is not None:
                if code != 0 and restarts < restart_limit:
                    restarts += 1
                    print(f"Test worker exited with status {code}; restarting {restarts}/{restart_limit} "
                          "with the same local fixture and durable databases.", flush=True)
                    current['process'] = subprocess.Popen(command)
                    continue
                raise RuntimeError(f"demo backend exited with status {code}; "
                                   f"worker restarts used {restarts}/{restart_limit}")
            for origin, process in zip(ORIGINS, processes, strict=True):
                if process.poll() is not None and origin not in reported:
                    print(f"Overlay {origin} stopped; remaining services stay online (no automatic restart).",
                          flush=True)
                    reported.add(origin)
            sleep(0.25)
    except KeyboardInterrupt:
        raise DemoStopped() from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", type=Path, required=True)
    parser.add_argument("--native", type=Path, required=True)
    parser.add_argument("--zone-manifest", type=Path, required=True)
    parser.add_argument("--zone-manifest-sha256", required=True)
    parser.add_argument("--port", type=int, default=8769)
    parser.add_argument("--enable-test-updates", action="store_true",
                        help="enable local signed Zone updates using public regtest fixture keys")
    parser.add_argument("--worker-restarts", type=int, default=0,
                        help="restart an abnormally exited test-update worker at most 0..3 times")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    if not 0 <= args.worker_restarts <= 3 or (args.worker_restarts and not args.enable_test_updates):
        parser.error("worker restarts require --enable-test-updates and a limit in 0..3")
    missing = [name for name in (*NAMESPACE_ENV, "YNS_OVERLAY_PACKAGE_DIR") if not os.environ.get(name)]
    if missing:
        parser.error("set required environment variables: " + ", ".join(missing))
    checkout = args.fourthgraph.resolve(strict=True)
    native = args.native.resolve(strict=True)
    manifest = args.zone_manifest.resolve(strict=True)
    if sha256(manifest.read_bytes()).hexdigest() != args.zone_manifest_sha256:
        parser.error("Zone WASM manifest digest mismatch")
    wasm = SimpleNamespace(manifest=manifest, manifest_sha256=args.zone_manifest_sha256)
    owner, agent, successor = _key(CHILD_BIDDER_SCALAR), _key(35), _key(36)
    old_handler = signal.signal(signal.SIGTERM, _interrupt)
    try:
        with TemporaryDirectory(prefix="yns-role-demo-") as directory, ExitStack() as stack:
            work = Path(directory).resolve()
            node = work / "node"
            node.mkdir()

            def observe(phase, snapshot, _observed_ns):
                if phase != "before_child_transfer":
                    raise RuntimeError("unexpected demo fixture phase")
                base = _provider_config(snapshot, checkout, wasm)
                providers, services, processes = {}, [], []
                for index, origin in enumerate(ORIGINS):
                    service_dir = work / f"provider-{index}"
                    config = base | {"store": "provider.sqlite"}
                    process, address = _host(stack, service_dir, config)
                    service = SignedOverlayBackend(config, service_dir)
                    _submit(address, config["route"]["child"]["beef"], service.authority.context["outpoint"]["vout"])
                    providers[origin] = address
                    services.append(service)
                    processes.append(process)
                _publish_snapshot(work, wasm, services, owner, agent)
                demo = {"schema": "yns.role-demo/1", "chain_config": base["chain_config"], "providers": providers,
                        **NOW, "name": "api.pay.mo", "kind": "A", "watermark_dir": str(work)}
                config_path = work / "demo.json"
                config_raw = json_bytes(demo)
                config_path.write_bytes(config_raw)
                if args.enable_test_updates:
                    from yns_zone_outbox import ZoneOutbox
                    ZoneOutbox.create(work / "outbox.sqlite")
                    sidecar_path, sidecar_pin = _sidecar(work, config_path, config_raw)
                    command = [sys.executable, str(HERE / "role_demo_regtest.py"), "--regtest-worker",
                               str(sidecar_path), sidecar_pin, str(args.port)]
                else:
                    command = [sys.executable, str(HERE / "role_demo_backend.py"), "--config", str(config_path),
                               "--config-sha256", sha256(config_raw).hexdigest(), "--port", str(args.port)]
                mode = "test-key updates enabled; source import is local SQLite" if args.enable_test_updates else "read-only"
                print(f"Local regtest: fixed view and simulated UTC; {mode}. Ctrl-C to stop.", flush=True)
                _supervise_worker(stack, command, processes, restart_limit=args.worker_restarts)

            try:
                run(checkout, native, node, child_policy=_policy(agent), child_successor_policy=_policy(successor),
                    child_index=format_ynsindex(ORIGINS[:2]), child_bid=True, on_view=observe)
            except DemoStopped:
                pass
        print("Demo stopped; temporary node and services cleaned up.", flush=True)
    except KeyboardInterrupt:
        print("Demo interrupted; temporary node and services cleaned up.", flush=True)
    finally:
        signal.signal(signal.SIGTERM, old_handler)


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "--regtest-worker":
        _worker(sys.argv[2], sys.argv[3], int(sys.argv[4]))
    else:
        main()
