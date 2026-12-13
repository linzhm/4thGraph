"""Resolve one direct fixed-gate Lease under a host-approved chain view."""

from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from time import perf_counter
from types import SimpleNamespace

from bsv_direct_compact import MAX_COMPACT_PACKET, CompactProvenance, verify_compact_packet
from bsv_zone_io import KIND, LABEL, decode, json_bytes, record_opening_value, wasm_state
from yns_direct_bundle import MAX_CONTEXT_BYTES, MAX_DELEGATION_CONTEXT_BYTES, decode_bytes, expand_coverage
from yns_direct_fixed_source import (
    DIRECT_FIXED_REVISION, DIRECT_FIXED_RULES_REVISION, compile_direct_fixed_profile, verify_direct_fixed_source,
)
from yns_outpoint_observation import verify_lease_coverage


DIRECT_PROFILE = "direct-fixed/1"
DIRECT_RULES = sha256(f"yns.{DIRECT_PROFILE}:{DIRECT_FIXED_RULES_REVISION}".encode("ascii")).hexdigest()
LOOKUP_SCHEMA = "yns.direct-fixed-lookup/1"
PUBLIC_PROFILE = "projects/namespace/reference/fixtures/direct-fixed-experiment/public-profile.json"
MAX_WORKER_INPUT = MAX_DELEGATION_CONTEXT_BYTES + MAX_CONTEXT_BYTES
MAX_COMPACT_WORKER_INPUT = MAX_COMPACT_PACKET + 1024 * 1024
MAX_WORKER_OUTPUT = 512 * 1024
MAX_SPEND_CLAIMS = 64
WORKER_TIMEOUT = 45


def direct_query(name, kind):
    """Return the root label and relative name for a top-level or delegated query."""
    labels = name.split(".") if isinstance(name, str) and len(name) <= 191 else ()
    if (len(labels) not in (1, 2, 3) or not all(LABEL.fullmatch(label) for label in labels)
            or not isinstance(kind, str) or not KIND.fullmatch(kind)):
        raise ValueError("expected a canonical direct Zone query")
    return labels[-1], ".".join(labels[:-1]) or "@"


def _local_profile(chain, checkout):
    from yns_namespace import _git

    params = json.loads(_git(checkout, "show", DIRECT_FIXED_REVISION + ":" + PUBLIC_PROFILE,
                             stdout=subprocess.PIPE).stdout)
    if params["chain_id"] != chain:
        raise ValueError("fixture policy and approved chain differ")
    return {"chain_id": bytes.fromhex(params["chain_id"]),
            "prefix_payees": tuple(map(bytes.fromhex, params["prefix_payees"])),
            "price_floor": params["price_floor"]}


def _open_lease_record(config, zone_root, relative, kind, proof, guards):
    def open_record(relative, kind, opening):
        return wasm_state(config, "verify_zone_record", root=zone_root,
                          key={"relative": relative, "kind": kind}, proof=opening)

    if guards is not None:
        policy, cut = guards
        if record_opening_value(open_record("@", "YNSOFFLINE", policy)) is not None:
            return {"status": "unsupported"}
        if relative == "@":
            if cut is not None:
                raise ValueError("apex query does not take a child cut opening")
        elif record_opening_value(open_record(relative, "YNSDELEGATION", cut)) is not None:
            return {"status": "evidence_unavailable"}
    return {"status": "current", "record": open_record(relative, kind, proof)}


def _verify_on_feed(config, chain_config, feed, label, relative, kind, route, *,
                    guards, measure=False, spend_claims=()):
    """Verify in an isolated approved session. Only replay may omit guards."""
    start = perf_counter()
    selected = chain_config["view"]
    if (type(route) is not dict or set(route) != {"schema", "target", "path_txids", "lease_outpoint",
                                                 "beef_b64", "blocks", "proof"}
            or route["schema"] != LOOKUP_SCHEMA or route["target"] != selected["target"]):
        raise ValueError("expected a direct proof for the independently approved target")
    beef = decode_bytes(route["beef_b64"])
    profile = compile_direct_fixed_profile(feed, **_local_profile(chain_config["chain"], chain_config["fourthgraph"]))
    target, height = selected["target"], selected["height"]
    lease = verify_direct_fixed_source(beef, feed, target=target,
        root_outpoint=chain_config["root_outpoint"], label=label, path_txids=route["path_txids"],
        lease_outpoint=route["lease_outpoint"], profile=profile)
    fields, output, position = lease.lease_candidate(feed, target=target)
    blocks = expand_coverage(route["blocks"], lease.lease_events())
    verdict = verify_lease_coverage(lease, feed, target=target, blocks=blocks)
    result = {"status": verdict["status"], "target": target, "height": height, "lease": fields}

    if result["status"] == "current":
        result.update(_open_lease_record(config, fields["zone_root"], relative, kind, route["proof"], guards))
    if spend_claims and result["status"] == "current":
        result["lease_spends"] = lease.spend_edges(spend_claims)
    if measure:
        result.update(position=position, lease_satoshis=output.value, receipts=lease.receipts,
                      coverage_blocks=len(blocks), beef_bytes=len(beef),
                      shared_context_bytes=len(json_bytes(route)),
                      full_hex_context_bytes=len(json_bytes({
                          **{key: value for key, value in route.items() if key != "beef_b64"},
                          "beef_hex": beef.hex(), "blocks": blocks,
                      })), verify_ms=round((perf_counter() - start) * 1000, 3))
    return result


def _failure(view):
    return {"status": "evidence_unavailable", "target": view["target"], "height": view["height"]}


def _check_profile(chain_config):
    if chain_config["profile"] != DIRECT_PROFILE or chain_config["rules"] != DIRECT_RULES:
        raise ValueError("expected the pinned direct fixed-gate policy")


def _is_delegated(payload):
    return type(payload) is dict and set(payload) == {"profile", "delegation"}


def is_compact_delegation(payload):
    from bsv_direct_delegation import DELEGATED_COMPACT_SCHEMA

    return (_is_delegated(payload) and type(payload["delegation"]) is dict
            and payload["delegation"].get("schema") == DELEGATED_COMPACT_SCHEMA)


def local_delegation_provenance(payload):
    return CompactProvenance.from_environment() if is_compact_delegation(payload) else None


def _context_limit(payload):
    return MAX_DELEGATION_CONTEXT_BYTES if _is_delegated(payload) else MAX_CONTEXT_BYTES


def direct_signed_authority(result):
    """Restore an Authority from the local direct_verify worker's signed result.

    The caller checks the BRC-24 output against the verified child before using
    this authority. Remote response objects are not inputs to this helper.
    """
    from bsv_offchain_authority import Authority, HASH160, HASH256, _check_apex, _hash, _height, _point
    from yns_fourthgraph import _fields
    from yns_offchain_wire import _context, parse_policy

    _fields("verified direct signed result", result, ("status", "target", "height", "lease", "parent_lease",
                                                     "effective_expiry_height", "authority"))
    if result["status"] != "signed":
        raise ValueError("expected an authenticated direct signed Zone")
    authority = _fields("verified signed authority", result["authority"], ("context", "policy_value"))
    context = _context(authority["context"])
    _check_apex(context["zone"])
    policy_value = authority["policy_value"]
    parse_policy(policy_value)

    lease_fields = ("lease_outpoint", "round_id", "owner_hash", "zone_root", "expiry_height")
    child = _fields("verified child Lease", result["lease"], lease_fields)
    parent = _fields("verified parent Lease", result["parent_lease"], lease_fields)
    child_point = _point(child["lease_outpoint"])
    parent_point = _point(parent["lease_outpoint"])
    height = _height(result["height"])
    expiry = min(_height(child["expiry_height"]), _height(parent["expiry_height"]))
    if (child_point != _point(context["outpoint"]) or child_point == parent_point
            or child["round_id"] != context["child_round"] or context["rules"] != DIRECT_RULES
            or expiry != _height(result["effective_expiry_height"]) or height >= expiry):
        raise ValueError("signed authority does not match the verified direct Lease heads")

    return Authority(
        domain=context["zone"], chain=context["network"], _namespace_root=_point(context["namespace_root"]),
        _child_root=_point(context["child_root"]), round_id=context["child_round"], rules=context["rules"],
        _outpoint=child_point, _parent_outpoint=parent_point,
        zone_root=_hash(child["zone_root"], HASH256, "child Zone root"),
        owner_hash160=_hash(child["owner_hash"], HASH160, "child Lease owner hash"),
        target=_hash(result["target"], HASH256, "approved view target"), height=height,
        effective_expiry_height=expiry, policy_value=policy_value,
    )


def direct_verify(config, chain_config, name, kind, payload, *, spend_claims=(), compact_provenance=None):
    """Verify a route and optionally match local claims to its Lease spend edges."""
    _check_profile(chain_config)
    direct_query(name, kind)
    view = chain_config["view"]
    try:
        compact = compact_provenance is not None
        if len(json_bytes(payload)) > (MAX_COMPACT_PACKET if compact else _context_limit(payload)):
            return _failure(view)
        request = {
            "manifest": str(config.manifest), "manifest_sha256": config.manifest_sha256,
            "chain_config": {**chain_config, "fourthgraph": str(chain_config["fourthgraph"])},
            "name": name, "kind": kind, "payload": payload,
        }
        if spend_claims:
            request["spend_claims"] = spend_claims
        if compact:
            request["compact_provenance"] = {"host": str(compact_provenance.host),
                                             "host_sha256": compact_provenance.host_sha256,
                                             "image_id": compact_provenance.image_id}
        request = json_bytes(request)
        if len(request) > (MAX_COMPACT_WORKER_INPUT if compact else MAX_WORKER_INPUT):
            return _failure(view)
        output = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve())], input=request,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=WORKER_TIMEOUT, check=True).stdout
        if not output or len(output) > MAX_WORKER_OUTPUT:
            return _failure(view)
        result = decode(output)
        if (type(result) is not dict or result.get("status") not in {
                "record", "record_absent", "expired", "unsupported", "evidence_unavailable", "signed"}
                or result.get("target") != view["target"] or result.get("height") != view["height"]):
            return _failure(view)
        return result
    except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError):
        return _failure(view)


def _spend_claims(request):
    rows = request.get("spend_claims", [])
    if type(rows) is not list or len(rows) > MAX_SPEND_CLAIMS:
        raise ValueError("too many local Lease spend claims")
    for row in rows:
        if (type(row) is not list or len(row) != 2
                or any(type(value) is not str or not re.fullmatch(r"[0-9a-f]{64}", value) for value in row)):
            raise ValueError("expected a transaction ID and confirmation block for each Lease spend claim")
    return frozenset(map(tuple, rows))


def _worker():
    if __name__ != "__main__":
        raise RuntimeError("run the direct verifier in an isolated process")
    import yns_namespace
    from yns_gossip import ConfirmedEvents

    raw = sys.stdin.buffer.read(MAX_COMPACT_WORKER_INPUT + 1)
    if not raw or len(raw) > MAX_COMPACT_WORKER_INPUT:
        raise ValueError("invalid direct work request size")
    request = decode(raw)
    compact = "compact_provenance" in request
    spend_claims = _spend_claims(request)
    chain_config = request["chain_config"]
    _check_profile(chain_config)
    payload = request["payload"]
    delegated = _is_delegated(payload)
    if compact and not delegated:
        if spend_claims:
            raise ValueError("compact delivery cannot authenticate later Lease spend claims")
    elif (len(raw) > MAX_WORKER_INPUT or type(payload) is not dict
          or (not delegated and set(payload) != {"profile", "route", "policy", "cut"})
          or payload["profile"] != DIRECT_PROFILE or len(json_bytes(payload)) > _context_limit(payload)):
        raise ValueError("expected bounded direct Zone evidence with guard openings")
    pins = CompactProvenance(**request["compact_provenance"]) if compact else None
    label, relative = direct_query(request["name"], request["kind"])
    if (delegated and relative == "@") or (not delegated and "." in relative):
        raise ValueError("direct proof does not match the requested name depth")
    view = chain_config["view"]
    checkout = chain_config["fourthgraph"]
    config = SimpleNamespace(manifest=request["manifest"], manifest_sha256=request["manifest_sha256"])
    yns_namespace.FOURTHGRAPH_REVISION = DIRECT_FIXED_REVISION
    with yns_namespace.approved_session(checkout):
        feed = ConfirmedEvents(view["checkpoint"], checkout)
        feed.register_branch(view["headers"], view["transaction_counts"], target=view["target"])
        if type(view["height"]) is not int or feed.target_height(view["target"]) != view["height"]:
            raise ValueError("selected target does not match the approved height")
        if delegated:
            from bsv_direct_delegation import verify_delegation

            result = verify_delegation(config, chain_config, feed, request["name"], request["kind"],
                                       payload["delegation"], spend_claims=spend_claims, compact_provenance=pins)
        elif compact:
            result = verify_compact_packet(config, chain_config, feed, request["name"], request["kind"], payload, pins)
        else:
            result = _verify_on_feed(config, chain_config, feed, label, relative, request["kind"],
                                     payload["route"], guards=(payload["policy"], payload["cut"]),
                                     spend_claims=spend_claims)
    if result["status"] == "current":
        value = record_opening_value(result.pop("record"))
        result["status"] = "record_absent" if value is None else "record"
        if value is not None:
            result["value"] = value
    elif result["status"] in ("spent", "evidence_unavailable"):
        result = _failure(view)
    response = json_bytes(result)
    if len(response) > MAX_WORKER_OUTPUT:
        raise ValueError("invalid direct work response size")
    sys.stdout.buffer.write(response)


if __name__ == "__main__":
    _worker()
