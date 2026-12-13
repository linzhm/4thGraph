#!/usr/bin/env python3
"""Package the retained www.mo UPDATE fixture for independent operator verification."""

import argparse
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "research" / "replay_direct_fixed_zone.py"
QUERY = {"name": "www.mo", "kind": "A"}
OLD_VALUE = "192.0.2.22"
NEW_VALUE = "192.0.2.23"


def _pinned(path, digest, limit):
    from bsv_zone_io import read_bounded

    raw = read_bounded(path, limit)
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"{path.name} differs from the supplied digest")
    return raw


def prepare_fixture(fixture, wasm, checkout, view_digest, evidence_digest):
    """Verify both contexts against the digest-pinned fixture exports."""
    from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES, direct_verify
    from bsv_peer_chain_event import DirectChainEventVerifier
    from bsv_zone_io import decode, json_bytes, wasm_state

    checkout = str(Path(checkout).resolve(strict=True))
    view_raw = _pinned(fixture / "view.json", view_digest, 1024 * 1024)
    evidence_raw = _pinned(fixture / "evidence.json", evidence_digest, 4 * 1024 * 1024)
    node_view, evidence = decode(view_raw), decode(evidence_raw)
    events = evidence["events"]
    update = events["update"]
    header_hashes = [sha256(sha256(bytes.fromhex(header)).digest()).digest()[::-1].hex()
                     for header in node_view["headers"]]
    checkpoint = node_view["checkpoint"]
    update_height = checkpoint["height"] + header_hashes.index(update["block_hash"]) + 1
    if node_view["views"]["settlement"]["height"] >= update_height:
        raise ValueError("expected UPDATE after the fixture's Lease settlement")

    configs, chains, leases = {}, {}, {}
    with TemporaryDirectory(prefix="yns-operator-www-") as directory:
        work = Path(directory)
        view_path, evidence_path, opening = (work / name for name in ("view.json", "evidence.json", "record.json"))
        # Run the existing packer on the exact captured inputs, in its own verifier session.
        view_path.write_bytes(view_raw)
        evidence_path.write_bytes(evidence_raw)
        for branch, value, selected, selection in (
            ("old", OLD_VALUE, node_view["views"]["settlement"], ["--phase", "settlement"]),
            ("new", NEW_VALUE, {"target": update["block_hash"], "height": update_height},
             ["--tip-height", str(update_height), "--lease-step", "update"]),
        ):
            records = [{"key": {"relative": "www", "kind": "A"}, "value": value}]
            record, policy, cut = (
                wasm_state(wasm, "prove_zone_record", records=records, key={"relative": relative, "kind": kind})
                for relative, kind in (("www", "A"), ("@", "YNSOFFLINE"), ("www", "YNSDELEGATION"))
            )
            opening.write_bytes(json_bytes(record))
            packed = subprocess.run(
                [sys.executable, "-B", str(RUNNER), "pack", "--checkout", checkout,
                 "--approved-view", str(view_path), "--view-sha256", view_digest,
                 "--evidence", str(evidence_path), "--record-proof", str(opening), *selection],
                capture_output=True, timeout=90,
            )
            if packed.returncode:
                raise ValueError(f"{branch} fixture route rejected: {packed.stderr[:512].decode(errors='replace')}")
            route = decode(packed.stdout)
            payload = {"profile": DIRECT_PROFILE, "route": route, "policy": policy, "cut": cut}
            count = selected["height"] - checkpoint["height"]
            hashes = header_hashes[:count]
            view = {"checkpoint": checkpoint, "headers": node_view["headers"][:count],
                    "transaction_counts": {block: node_view["transaction_counts"][block] for block in hashes},
                    **selected}
            config = {"profile": DIRECT_PROFILE, "chain": node_view["genesis"], "rules": DIRECT_RULES,
                      "root_outpoint": node_view["root_outpoint"], "view": view}
            configs[branch] = {**config, "domain": "mo", **QUERY, "payload": payload}
            chains[branch] = {**config, "fourthgraph": checkout}
            verified = direct_verify(wasm, chains[branch], QUERY["name"], QUERY["kind"], payload)
            if ((verified["status"], verified.get("value"), verified["target"], verified["height"])
                    != ("record", value, view["target"], view["height"])
                    or verified["lease"]["lease_outpoint"] != route["lease_outpoint"]):
                raise ValueError(f"{branch} fixture does not resolve to the expected record and Lease")
            leases[branch] = verified["lease"]

    old, new = leases["old"], leases["new"]
    if (any(old[field] != new[field] for field in ("owner_hash", "round_id", "expiry_height"))
            or old["lease_outpoint"] == new["lease_outpoint"] or old["zone_root"] == new["zone_root"]):
        raise ValueError("expected an UPDATE that preserves the Lease owner, round and expiry")
    verified_update = DirectChainEventVerifier(chains["new"]).verify(
        update, {"txid": new["lease_outpoint"]["txid"], "block_hash": update["block_hash"]},
        spent_outpoint=old["lease_outpoint"],
    )
    if (verified_update["input_index"], verified_update["height"]) != (0, update_height):
        raise ValueError("UPDATE does not spend the old Lease at the expected confirmation")
    return configs, chains, leases, verified_update, events


def main():
    sys.path[:0] = [str(ROOT / "python"), str(ROOT / "fourthgraph" / "namespace")]
    from bsv_peer_chain_event import DirectChainEventVerifier
    from bsv_zone_io import json_bytes
    from yns_direct_fixed_source import DIRECT_FIXED_REVISION

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True, help="directory containing view.json and evidence.json")
    parser.add_argument("--view-sha256", required=True, help="independently supplied fixture view digest")
    parser.add_argument("--evidence-sha256", required=True, help="independently supplied fixture evidence digest")
    parser.add_argument("--checkout", type=Path, required=True, help="pinned 4thGraph verifier checkout")
    parser.add_argument("--zone-manifest", type=Path, required=True)
    parser.add_argument("--zone-manifest-sha256", required=True)
    parser.add_argument("output", type=Path, help="new ZIP file in an existing directory")
    args = parser.parse_args()

    try:
        if os.path.lexists(args.output):
            raise ValueError("choose a new fixture ZIP path")
        parent = args.output.parent.resolve(strict=True)
        if not parent.is_dir():
            raise ValueError("fixture destination parent must be a directory")
        wasm = SimpleNamespace(manifest=args.zone_manifest.resolve(strict=True),
                               manifest_sha256=args.zone_manifest_sha256)
        configs, chains, leases, update, events = prepare_fixture(
            args.fixture, wasm, args.checkout, args.view_sha256, args.evidence_sha256,
        )
        original = events["settle"]
        settled = DirectChainEventVerifier(chains["old"]).verify(
            original, {"txid": leases["old"]["lease_outpoint"]["txid"], "block_hash": original["block_hash"]},
        )
        files = {f"provider-{branch}.json": json_bytes(config) for branch, config in configs.items()}
        receipt = {
            "schema": "yns.operator-www-fixture/1",
            "scope": "offline-regtest-fixture",
            "query": QUERY,
            "genesis": chains["old"]["chain"],
            "checkpoint": chains["old"]["view"]["checkpoint"],
            "root_outpoint": chains["old"]["root_outpoint"],
            "rules": chains["old"]["rules"],
            "fourthgraph_revision": DIRECT_FIXED_REVISION,
            "zone_manifest_sha256": args.zone_manifest_sha256,
            "view_sha256": args.view_sha256,
            "evidence_sha256": args.evidence_sha256,
            "leases": {
                branch: {
                    "outpoint": leases[branch]["lease_outpoint"],
                    "zone_root": leases[branch]["zone_root"],
                    "expiry_height": leases[branch]["expiry_height"],
                    "confirmation": {key: event[key] for key in ("block_hash", "height", "position")},
                    "selected_view": {key: chains[branch]["view"][key] for key in ("target", "height")},
                }
                for branch, event in (("old", settled), ("new", update))
            },
            "files": {name: {"bytes": len(raw), "sha256": sha256(raw).hexdigest()} for name, raw in files.items()},
        }
        with TemporaryDirectory(prefix=".yns-www-fixture-", dir=parent) as directory:
            staged = Path(directory) / "fixture.zip"
            with ZipFile(staged, "x") as archive:
                for name, raw in (*files.items(), ("receipt.json", json_bytes(receipt))):
                    archive.writestr(ZipInfo(name), raw, compress_type=ZIP_DEFLATED, compresslevel=9)
            # Publish the complete package atomically and reject an existing
            # destination, including one created by a concurrent invocation.
            os.link(staged, parent / args.output.name)
    except (ImportError, KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f"operator fixture rejected: {error}\n")


if __name__ == "__main__":
    main()
