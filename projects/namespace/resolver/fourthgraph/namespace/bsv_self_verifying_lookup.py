#!/usr/bin/env python3
"""Collect and verify portable YNS evidence at an explicitly historical view."""

from argparse import ArgumentParser
from hashlib import sha256
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from bsv_direct_compact import COMPACT_SCHEMA, COMPACT_SUCCESSOR_SCHEMA, CompactProvenance
from bsv_direct_lookup import (_is_delegated, direct_query, direct_signed_authority, direct_verify,
                               is_compact_delegation)
from bsv_offchain_authority import verify_fixed_slot_authority
from bsv_offchain_resolution import check_signed_lookup
from bsv_signed_overlay_client import _call, _signed_record_packet, fetch_verified_direct_route, operator_overlay_lookup
from bsv_signed_zone_discovery import NSCache
from bsv_zone_io import decode as _decode, json_bytes as _json_bytes, read_bounded as _read
from yns_offchain_wire import validate_time_interval


SCHEMA = "yns.fixed-slot-record-evidence/1"
DIRECT_SCHEMA = "yns.direct-record-evidence/1"
MAX_EVIDENCE_BYTES = 4 * 1024 * 1024


def make_evidence(route, packet, *, index_proof=None):
    """Bundle public proofs. The root, rules, verifier and chain view stay local."""
    if type(route) is not dict or type(packet) is not dict:
        raise ValueError("expected the chain route and signed record packet")
    evidence = {"schema": SCHEMA, "route": route, "record": packet}
    if index_proof is not None:
        evidence["index_proof"] = index_proof
    raw = _json_bytes(evidence)
    if len(raw) > MAX_EVIDENCE_BYTES:
        raise ValueError("YNS evidence exceeds the fixed-slot profile limit")
    return raw


def verify_historical_evidence(config, raw, *, apex, name, kind, time_low, time_high, compact_provenance=None):
    """Check the entire proof chain against the verifier's historical inputs.

    `config` is the verifier's approval of the Root, rule set, WASM and
    native-valid chain view. None of these can be supplied by `raw`. The
    packet verifies a signed statement's terms against those inputs. Its
    signature and validity interval alone do not prove that the statement
    existed at the historical block or UTC time. This function does not select
    the best chain, establish present state, or read/write online watermarks.
    """
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_EVIDENCE_BYTES:
        raise ValueError("expected bounded YNS evidence bytes")
    evidence = _decode(raw)
    if type(evidence) is dict and evidence.get("schema") == DIRECT_SCHEMA:
        if (set(evidence) not in ({"schema", "route"}, {"schema", "route", "record"})
                or type(evidence["route"]) is not dict
                or ("record" in evidence and type(evidence["record"]) is not dict)):
            raise ValueError("unrecognized direct evidence envelope")
        route = evidence["route"]
        _direct_apex(apex, name, kind, route)
        pins = compact_provenance if (is_compact_delegation(route)
                                      or route.get("schema") in (COMPACT_SCHEMA, COMPACT_SUCCESSOR_SCHEMA)) else None
        wasm = _wasm(config)
        result = direct_verify(wasm, config, name, kind, route, compact_provenance=pins)
        return _direct_result(config, wasm, result, evidence.get("record"), raw, name, kind, time_low, time_high)

    required = {"schema", "route", "record"}
    if (type(evidence) is not dict or not required <= set(evidence) <= required | {"index_proof"}
            or evidence["schema"] != SCHEMA):
        raise ValueError("unrecognized fixed-slot evidence envelope")
    view = config["view"]
    authority = verify_fixed_slot_authority(config, apex, evidence["route"],
                                            target=view["target"], height=view["height"])
    wasm = _wasm(config)
    nameservers = None
    if "index_proof" in evidence:
        nameservers = NSCache(ttl=0).verify_and_store(wasm, authority, evidence["index_proof"])
    return _signed_result(wasm, authority, evidence["record"], raw, name, kind, time_low, time_high, nameservers)


def _wasm(config):
    return SimpleNamespace(manifest=config["manifest"], manifest_sha256=config["manifest_sha256"])


def _signed_result(wasm, authority, packet, raw, name, kind, time_low, time_high, nameservers=None):
    if type(packet) is not dict or set(packet) != {"authorization", "snapshot", "proof"}:
        raise ValueError("signed record evidence required by the authenticated policy")
    answer = check_signed_lookup(wasm, authority, name, kind, **packet, time_low=time_low, time_high=time_high)
    return {"status": answer.outcome, "verification_scope": "historical",
            "snapshot_existence_at_time": "not_proven", "name": name, "kind": kind, "value": answer.value,
            "network": authority.chain, "namespace_root": authority.context["namespace_root"],
            "rules": authority.rules, "target": authority.target, "height": authority.height,
            "parent_outpoint": authority.parent_outpoint, "control_outpoint": authority.control_outpoint,
            "effective_expiry_height": authority.effective_expiry_height, "lease_zone_root": authority.zone_root,
            "signed_zone_root": answer.root, "sequence": answer.sequence, "snapshot_digest": answer.digest,
            "not_after": answer.not_after, "nameservers": nameservers,
            "evidence_sha256": sha256(raw).hexdigest()}


def _direct_apex(apex, name, kind, route):
    label, _ = direct_query(name, kind)
    if apex != (".".join(name.split(".")[-2:]) if _is_delegated(route) else label):
        raise ValueError("query does not match the approved Zone apex")


def _direct_result(config, wasm, result, packet, raw, name, kind, time_low, time_high):
    validate_time_interval(time_low, time_high)
    status = result["status"]
    if status == "signed" and packet is not None:
        authority = direct_signed_authority(result)
        return _signed_result(wasm, authority, packet, raw, name, kind, time_low, time_high)
    if packet is not None and status in {"record", "record_absent"}:
        raise ValueError("record packet requires verified signed authority")
    answer = {"status": "evidence_unavailable" if status == "signed" else status,
              "verification_scope": "historical", "name": name, "kind": kind,
              "network": config["chain"], "namespace_root": config["root_outpoint"], "rules": config["rules"],
              "target": result["target"], "height": result["height"], "evidence_sha256": sha256(raw).hexdigest()}
    if lease := result.get("lease"):
        point = lease["lease_outpoint"]
        answer.update(control_outpoint=f"{point['txid']}:{point['vout']}", lease_zone_root=lease["zone_root"],
                      effective_expiry_height=result.get("effective_expiry_height", lease["expiry_height"]))
    if parent := result.get("parent_lease"):
        point = parent["lease_outpoint"]
        answer["parent_outpoint"] = f"{point['txid']}:{point['vout']}"
    if status == "record":
        answer["value"] = result["value"]
    elif status == "record_absent":
        answer["value"] = None
    return answer


def collect_direct_historical_evidence(config, *, apex, name, kind, time_low, time_high, send, origin,
                                       compact_provenance=None):
    """Capture public evidence from one configured source and verify it before export."""
    validate_time_interval(time_low, time_high)
    wasm = _wasm(config)
    route, result, _ = fetch_verified_direct_route(wasm, config, name, kind, send, origin,
                                                   compact_provenance=compact_provenance)
    _direct_apex(apex, name, kind, route)
    evidence = {"schema": DIRECT_SCHEMA, "route": route}
    packet = None
    if result["status"] == "signed":
        authority = direct_signed_authority(result)
        context, _ = _call(send, origin, authority, "record", name=name, kind=kind)
        packet = _signed_record_packet(context)
        evidence["record"] = packet
    raw = _json_bytes(evidence)
    if len(raw) > MAX_EVIDENCE_BYTES:
        raise ValueError("YNS evidence exceeds the direct profile limit")
    return raw, _direct_result(config, wasm, result, packet, raw, name, kind, time_low, time_high)


def _publish_new(path, raw):
    parent = path.parent.resolve(strict=True)
    with TemporaryDirectory(prefix=".yns-evidence-", dir=parent) as directory:
        staged = Path(directory) / "evidence.json"
        staged.write_bytes(raw)
        os.link(staged, parent / path.name)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--local-approval", required=True, type=Path,
                        help="local verifier configuration and independently selected chain view")
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--apex", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--kind", required=True)
    parser.add_argument("--utc-lower", required=True, type=int)
    parser.add_argument("--utc-upper", required=True, type=int)
    parser.add_argument("--collect-from", metavar="ORIGIN", help="write new direct evidence from a configured Overlay")
    parser.add_argument("--sources", type=Path, help="local map of approved Overlay origins")
    parser.add_argument("--compact-provenance", action="store_true", help="use the locally pinned V8 verifier")
    args = parser.parse_args()
    if (args.collect_from is None) != (args.sources is None):
        parser.error("supply --collect-from and --sources together")
    local = args.local_approval.resolve(strict=True)
    config = _decode(_read(local, MAX_EVIDENCE_BYTES))
    for field in ("manifest", "fourthgraph"):
        config[field] = str(local.parent / config[field])
    query = {"apex": args.apex, "name": args.name, "kind": args.kind, "time_low": args.utc_lower,
             "time_high": args.utc_upper,
             "compact_provenance": CompactProvenance.from_environment() if args.compact_provenance else None}
    if args.collect_from is None:
        result = verify_historical_evidence(config, _read(args.evidence, MAX_EVIDENCE_BYTES), **query)
    else:
        if os.path.lexists(args.evidence):
            parser.error("choose a new evidence file")
        sources = args.sources.resolve(strict=True)
        send = operator_overlay_lookup(_decode(_read(sources, 64 * 1024)), directory=sources.parent)
        raw, result = collect_direct_historical_evidence(config, send=send, origin=args.collect_from, **query)
        _publish_new(args.evidence, raw)
    print(_json_bytes(result).decode("ascii"))


if __name__ == "__main__":
    try:
        main()
    except (OSError, TypeError, KeyError, ValueError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(2)
