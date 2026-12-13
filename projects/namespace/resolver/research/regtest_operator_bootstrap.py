#!/usr/bin/env python3
"""Capture and import the public www.mo regtest blocks for operator acceptance."""

from argparse import ArgumentParser
from decimal import Decimal
from hashlib import sha256
from http.client import HTTPException
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "python"), str(ROOT / "fourthgraph" / "namespace")]

from bsv_overlay_node_approval import _CookieRPC
from bsv_zone_io import decode, json_bytes, read_bounded, save_atomic
from research.prepare_operator_www_fixture import NEW_VALUE, OLD_VALUE, QUERY
from research.replay_direct_fixed_zone import LIFECYCLE_EVIDENCE_SCHEMA, LIFECYCLE_VIEW_SCHEMA


SCHEMA = "yns.regtest-update-bootstrap/1"
PRODUCER = "bfb5fb3db9a1fe79d1fafd5db995a41aad5dc2b6"
GENESIS = "0f9188f13cb7b2c71f2a335e3a4fc328bf5beb436012afca590b1a11466e2206"
NODE_VERSION = 101020300
SETTLEMENT_HEIGHT = 112
UPDATE_HEIGHT = 114
LEASE_RESERVE = 22_000
MAX_BLOCK_BYTES = 4 * 1024 * 1024
MAX_BOOTSTRAP_BYTES = 32 * 1024 * 1024
MAX_MANIFEST_BYTES = 256 * 1024
PROOF_FILES = {"view.json": 1024 * 1024, "evidence.json": 4 * 1024 * 1024}


class _BootstrapRPC(_CookieRPC):
    # submitblock encodes one already verified fixture block as hexadecimal.
    request_limit = 2 * MAX_BLOCK_BYTES + 1024
    timeout = 30


def _sha(raw):
    return sha256(raw).hexdigest()


def _display_hash(raw):
    return sha256(sha256(raw).digest()).digest()[::-1].hex()


def _file_pin(raw):
    return {"bytes": len(raw), "sha256": _sha(raw)}


def _block_name(height):
    return f"{height:06d}.blk"


def _block_entry(raw, height, previous):
    if not 80 < len(raw) <= MAX_BLOCK_BYTES or raw[4:36][::-1].hex() != previous:
        raise ValueError(f"unexpected regtest block size or parent at height {height}")
    return {"height": height, "file": _block_name(height), "hash": _display_hash(raw[:80]), **_file_pin(raw)}


def _proof_exports(fixture):
    return {name: read_bounded(fixture / name, limit) for name, limit in PROOF_FILES.items()}


def _check_exports(manifest, blocks, proof_exports):
    view = decode(proof_exports["view.json"])
    evidence = decode(proof_exports["evidence.json"])
    if (view["schema"] != LIFECYCLE_VIEW_SCHEMA or evidence["schema"] != LIFECYCLE_EVIDENCE_SCHEMA
            or view["genesis"] != GENESIS
            or any(evidence[field] != value for field, value in view.items() if field != "schema")
            or view["views"]["expiry"] != manifest["exported_fixture_tip"]):
        raise ValueError("bootstrap contains different view and evidence exports")

    checkpoint = view["checkpoint"]["height"]
    if (not 0 < checkpoint < SETTLEMENT_HEIGHT
            or manifest["blocks"][checkpoint - 1]["hash"] != view["checkpoint"]["block_hash"]
            or view["headers"][:UPDATE_HEIGHT - checkpoint] != [block[:80].hex() for block in blocks[checkpoint:]]):
        raise ValueError("proof view headers do not match the raw regtest blocks")

    for branch, step, height in (("old", "settle", SETTLEMENT_HEIGHT), ("new", "update", UPDATE_HEIGHT)):
        event = evidence["events"][step]
        boundary = manifest["boundaries"][branch]
        target = manifest["blocks"][height - 1]["hash"]
        outpoint = _display_hash(bytes.fromhex(event["transaction_hex"])) + ":0"
        actual = boundary["height"], boundary["block_hash"], event["block_hash"], boundary["lease_outpoint"]
        if actual != (height, target, target, outpoint) or not re.fullmatch(
                r"[0-9a-f]{64}", boundary["lease_lock_sha256"]):
            raise ValueError(f"{branch} Lease does not match the approved proof export")
    if view["views"]["settlement"] != {
            "height": SETTLEMENT_HEIGHT, "target": manifest["boundaries"]["old"]["block_hash"]}:
        raise ValueError("unexpected settlement view")


def read_bootstrap(fixture, manifest_sha256):
    """Read approved bytes once and validate them before any node submission."""
    raw_manifest = read_bounded(fixture / "manifest.json", MAX_MANIFEST_BYTES)
    if _sha(raw_manifest) != manifest_sha256:
        raise ValueError("bootstrap manifest differs from the approved digest")
    manifest = decode(raw_manifest)
    if (manifest["schema"], manifest["producer_revision"], manifest["genesis"], manifest["node"],
            manifest["raw_blocks_through"], len(manifest["blocks"])) != (
            SCHEMA, PRODUCER, GENESIS, "Bitcoin SV version v1.2.3", UPDATE_HEIGHT, UPDATE_HEIGHT):
        raise ValueError("unexpected www.mo bootstrap profile")

    blocks = []
    previous = GENESIS
    raw_bytes = 0
    for height, row in enumerate(manifest["blocks"], 1):
        block = read_bounded(fixture / "blocks" / _block_name(height), MAX_BLOCK_BYTES)
        raw_bytes += len(block)
        if raw_bytes > MAX_BOOTSTRAP_BYTES:
            raise ValueError("raw regtest bootstrap exceeds its byte limit")
        if row != _block_entry(block, height, previous):
            raise ValueError(f"regtest block file differs from the approved manifest at height {height}")
        previous = row["hash"]
        blocks.append(block)

    proof_exports = _proof_exports(fixture)
    if manifest["files"] != {name: _file_pin(raw) for name, raw in proof_exports.items()}:
        raise ValueError("view or evidence file differs from the approved manifest")
    _check_exports(manifest, blocks, proof_exports)
    return manifest, blocks


def _selected(rpc):
    state = rpc("getblockchaininfo")
    if state["chain"] != "regtest":
        raise ValueError("expected a local regtest node")
    return state["blocks"], state["bestblockhash"]


def _check_boundary(rpc, manifest, branch):
    boundary = manifest["boundaries"][branch]
    expected = boundary["height"], boundary["block_hash"]
    if _selected(rpc) != expected:
        raise ValueError(f"node did not select the approved {branch} boundary")
    before, _, vout = boundary["lease_outpoint"].partition(":")
    other = manifest["boundaries"]["new" if branch == "old" else "old"]
    after = other["lease_outpoint"].split(":")[0]
    coin = rpc("gettxout", before, int(vout), False)
    if (not coin or coin["bestblock"] != boundary["block_hash"] or coin["confirmations"] != 1
            or type(coin["value"]) not in (int, float) or Decimal(str(coin["value"])) * 100_000_000 != LEASE_RESERVE
            or _sha(bytes.fromhex(coin["scriptPubKey"]["hex"])) != boundary["lease_lock_sha256"]
            or rpc("gettxout", after, 0, False) is not None):
        raise ValueError(f"node did not verify the approved {branch} Lease output")
    return boundary


def import_bootstrap(rpc, manifest, blocks, through):
    """Advance a matching local prefix. A retry starts at the native tip."""
    if through not in (SETTLEMENT_HEIGHT, UPDATE_HEIGHT):
        raise ValueError("expected the settlement (H112) or UPDATE (H114) target")
    if rpc("getnetworkinfo")["version"] != NODE_VERSION or rpc("getblockhash", 0) != GENESIS:
        raise ValueError("expected the approved BSV Node v1.2.3 regtest genesis")
    start, target = _selected(rpc)
    if (type(start) is not int or not 0 <= start <= through
            or target != (GENESIS if start == 0 else manifest["blocks"][start - 1]["hash"])):
        raise ValueError("node tip is not a usable prefix of the approved bootstrap")

    for height in range(start + 1, through + 1):
        if rpc("submitblock", blocks[height - 1].hex()) is not None:
            raise ValueError(f"the node rejected the approved block at height {height}")
        if _selected(rpc) != (height, manifest["blocks"][height - 1]["hash"]):
            raise ValueError(f"the node did not select the approved block at height {height}")
    branch = "old" if through == SETTLEMENT_HEIGHT else "new"
    return {"start_height": start, "submitted_blocks": through - start,
            "selected": _check_boundary(rpc, manifest, branch)}


def _check_producer(checkout):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(checkout), *args], text=True, timeout=15).strip()

    if git("rev-parse", "HEAD") != PRODUCER or git("status", "--porcelain"):
        raise ValueError(f"capture requires a clean 4thGraph producer at {PRODUCER}")


def capture_bootstrap(output, checkout, wasm):
    """Keep the proof exports and raw blocks from one producer node run."""
    _check_producer(checkout)
    sys.path.insert(0, str(checkout / "projects" / "namespace" / "reference"))
    from namespace_project.direct_fixed_bid import tx
    from verify_direct_fixed_delivery_node import exercise
    from verify_direct_fixed_lifecycle_node import exercise_lifecycle
    from verify_node import IMAGE, NODE_ARGS, node
    from bsv_zone_io import wasm_state

    zones = {branch: wasm_state(wasm, "zone_root", records=[
        {"key": {"relative": "www", "kind": QUERY["kind"]}, "value": value}])["zone"]
             for branch, value in (("old", OLD_VALUE), ("new", NEW_VALUE))}
    output.mkdir()
    (output / "blocks").mkdir()
    boundaries = {}

    def on_delivery(rpc, address, policy, root, settled, height, *, events):
        if height != SETTLEMENT_HEIGHT:
            raise ValueError("unexpected fixture settlement height")
        boundaries["old"] = {
            "height": height, "block_hash": rpc("getbestblockhash"), "lease_outpoint": settled.txid() + ":0",
            "lease_lock_sha256": _sha(settled.outputs[0].script),
        }
        return exercise_lifecycle(rpc, address, policy, root, settled, height, events=events,
                                  updated_zone=bytes.fromhex(zones["new"]))

    with TemporaryDirectory(prefix="yns-bootstrap-producer-") as directory:
        with node(Path(directory).resolve()) as (rpc, version):
            if rpc("getblockhash", 0) != GENESIS or rpc("getblockcount") != "0":
                raise ValueError("capture requires a fresh regtest producer node")
            report = exercise(rpc, version, winner_zone_root=bytes.fromhex(zones["old"]),
                              evidence=output / "evidence.json", view_out=output / "view.json",
                              on_delivery=on_delivery)
            proof_exports = _proof_exports(output)
            view = decode(proof_exports["view.json"])
            events = decode(proof_exports["evidence.json"])["events"]
            update = report["lifecycle"]["confirmed"][0]
            terminal = tx.Transaction.parse(bytes.fromhex(events["update"]["transaction_hex"]))
            if (update["operation"] != "update" or update["height"] != UPDATE_HEIGHT
                    or update["txid"] != terminal.txid() or update["inputs"][0] != boundaries["old"]["lease_outpoint"]):
                raise ValueError("unexpected producer UPDATE")
            boundaries["new"] = {
                "height": UPDATE_HEIGHT, "block_hash": update["block"], "lease_outpoint": terminal.txid() + ":0",
                "lease_lock_sha256": _sha(terminal.outputs[0].script),
            }

            rows, raw_blocks = [], []
            previous = GENESIS
            raw_bytes = 0
            for height in range(1, UPDATE_HEIGHT + 1):
                target = rpc("getblockhash", height)
                block_hex = rpc("getblock", target, 0)
                if len(block_hex) > 2 * MAX_BLOCK_BYTES:
                    raise ValueError(f"producer block exceeds the fixture limit at height {height}")
                block = bytes.fromhex(block_hex)
                raw_bytes += len(block)
                row = _block_entry(block, height, previous)
                if target != row["hash"] or raw_bytes > MAX_BOOTSTRAP_BYTES:
                    raise ValueError(f"unexpected producer block at height {height}")
                previous = target
                rows.append(row)
                raw_blocks.append(block)
                (output / "blocks" / row["file"]).write_bytes(block)

    manifest = {
        "schema": SCHEMA, "scope": "local isolated BSV regtest bootstrap", "producer_revision": PRODUCER,
        "node": version, "node_image": IMAGE, "node_arguments": list(NODE_ARGS), "genesis": GENESIS,
        "raw_blocks_through": UPDATE_HEIGHT, "exported_fixture_tip": view["views"]["expiry"], "zone_roots": zones,
        "boundaries": boundaries, "files": {name: _file_pin(raw) for name, raw in proof_exports.items()},
        "blocks": rows,
    }
    _check_exports(manifest, raw_blocks, proof_exports)
    manifest_raw = json_bytes(manifest) + b"\n"
    save_atomic(output / "manifest.json", manifest_raw)
    return _sha(manifest_raw), manifest, raw_blocks


def main():
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    capture = commands.add_parser("capture", help="capture the fixture on a new isolated Apple Container node")
    capture.add_argument("output", type=Path, help="new output directory")
    capture.add_argument("--producer", type=Path, required=True)
    capture.add_argument("--zone-manifest", type=Path, required=True)
    capture.add_argument("--zone-manifest-sha256", required=True)
    validate = commands.add_parser("validate", help="validate approved archive bytes without node RPC")
    load = commands.add_parser("import", help="validate and submit blocks to an independently managed regtest node")
    for command in (validate, load):
        command.add_argument("fixture", type=Path)
        command.add_argument("--manifest-sha256", required=True)
    load.add_argument("--through", type=int, choices=(SETTLEMENT_HEIGHT, UPDATE_HEIGHT), required=True)
    load.add_argument("--rpc-url", required=True)
    load.add_argument("--rpc-cookie", type=Path, required=True)
    args = parser.parse_args()

    try:
        imported = {}
        if args.command == "capture":
            wasm = SimpleNamespace(manifest=args.zone_manifest, manifest_sha256=args.zone_manifest_sha256)
            digest, manifest, blocks = capture_bootstrap(args.output.resolve(), args.producer.resolve(strict=True), wasm)
        else:
            digest = args.manifest_sha256
            manifest, blocks = read_bootstrap(args.fixture.resolve(strict=True), digest)
            if args.command == "import":
                imported = import_bootstrap(_BootstrapRPC(args.rpc_url, args.rpc_cookie), manifest, blocks, args.through)
        print(json_bytes({
            "schema": SCHEMA,
            "status": "ok",
            "manifest_sha256": digest,
            "raw_block_bytes": sum(map(len, blocks)),
            "files": manifest["files"],
            "boundaries": manifest["boundaries"],
            **imported,
        }).decode("ascii"))
    except (HTTPException, ImportError, KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()
