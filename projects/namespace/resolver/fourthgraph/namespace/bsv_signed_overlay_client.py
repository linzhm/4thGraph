"""Resolve YNS over a caller-provided BRC-24 transport and verify the evidence locally."""

from dataclasses import dataclass
from http.client import HTTPException
import json
from pathlib import Path
import re
import subprocess
from types import SimpleNamespace

from bsv_offchain_authority import verify_fixed_slot_authority
from bsv_direct_compact import COMPACT_SERVICE
from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES, direct_query, direct_verify, is_compact_delegation
from bsv_offchain_resolution import check_signed_lookup, record_key
from bsv_signed_zone_discovery import DiscoveryResult, configured_origins, discover_ns, provider_candidates
from bsv_signed_zone_store import ArchiveRef
from bsv_zone_io import DNS_KINDS, dns_relative_name, record_opening_value, wasm_state as _wasm


SERVICE = "ls_yns_signed_zone_v1"
SDK_LOOKUP = Path(__file__).with_name("overlay") / "lookup.mjs"
ERRORS = (OSError, HTTPException, ValueError, KeyError, TypeError)
_LOOPBACK = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})")


def loopback_lookup(address, question, *, compact_route=True, http_gzip=None):
    """Exercise the official SDK using one locally configured Overlay host.

    The local transport requests the bounded compact route profile by default.
    Set compact_route=False for an uncompressed route context. Direct-pay
    lookups negotiate HTTP gzip by default. Set http_gzip=False to request
    identity HTTP coding.
    """
    return _sdk_lookup(address, question, compact_route=compact_route, http_gzip=http_gzip)


def _sdk_lookup(address, question, *, compact_route=True, http_gzip=None, tls_ca=None):
    if (compact_route and question["service"] == SERVICE and question["query"].get("operation") == "route"
            and "route_encoding" not in question["query"]):
        question = question | {"query": question["query"] | {"route_encoding": "yns-gzip-v1"}}
    if http_gzip is None:
        http_gzip = (question["service"] == SERVICE and question["query"].get("operation") in
                     ("route", "record", "inventory", "archive")
                     and question["query"].get("authority_profile") == DIRECT_PROFILE)
    command = ["node", str(SDK_LOOKUP), address]
    if http_gzip:
        command.append("--gzip")
    if tls_ca is not None:
        command.extend(("--tls-ca", str(tls_ca)))
    try:
        result = subprocess.run(command, input=json.dumps(question, separators=(",", ":")),
                                text=True, capture_output=True, timeout=15)
    except subprocess.TimeoutExpired as error:
        raise TimeoutError("BRC-24 lookup process exceeded its deadline") from error
    if result.returncode:
        detail = result.stderr.strip().splitlines()
        raise ValueError(detail[-1][:512] if detail else "BRC-24 lookup failed")
    return json.loads(result.stdout)


def operator_overlay_lookup(sources, *, directory):
    """Build a BRC-24 send callback from operator-owned endpoints and trust roots.

    String values address a local HTTP Overlay. An object pairs an HTTPS
    endpoint with that source's CA file. Proofs may order allowed logical
    origins, while the local mapping alone determines where the SDK connects.
    """
    if type(sources) is not dict or not sources:
        raise ValueError("configure at least one Overlay proof source")
    directory = Path(directory).resolve()
    endpoints = {}
    for origin in configured_origins(sources):
        source = sources[origin]
        if type(source) is str:
            match = _LOOPBACK.fullmatch(source)
            if match is None or int(match[1]) > 65535:
                raise ValueError("operator HTTP source must be a loopback endpoint")
            endpoints[origin] = (source, None)
            continue
        if (type(source) is not dict or source.keys() != {"endpoint", "tls_ca"}
                or type(source["endpoint"]) is not str or not source["endpoint"].startswith("https://")
                or type(source["tls_ca"]) is not str or not source["tls_ca"]):
            raise ValueError("operator HTTPS source requires an endpoint and a dedicated CA file")
        endpoints[origin] = (source["endpoint"], directory / source["tls_ca"])

    def send(origin, question):
        endpoint, tls_ca = endpoints[origin]
        return _sdk_lookup(endpoint, question, tls_ca=tls_ca)

    return send


def _question(domain, target, height, operation, **details):
    return {"service": SERVICE, "query": {"domain": domain, "target": target, "height": height,
                                          "operation": operation, **details}}


def _one(reply, point=None):
    items = reply["outputs"]
    if not isinstance(items, list) or len(items) > 1:
        raise ValueError("expected a single responsive Lease output")
    if not items:
        raise ValueError("Overlay does not have evidence for the requested view and key")
    output = items[0]
    if (not isinstance(output["txid"], str) or not re.fullmatch(r"[0-9a-f]{64}", output["txid"])
            or type(output["outputIndex"]) is not int or not 0 <= output["outputIndex"] <= 0xffffffff):
        raise ValueError("invalid Overlay output reference")
    if point is not None and (output["txid"], output["outputIndex"]) != (point["txid"], point["vout"]):
        raise ValueError("Overlay response does not name the authenticated Lease output")
    return output["context"]


def direct_route(config, chain_config, name, kind, send, origin, *, compact_provenance=None):
    """Verify a provider's route and bind it to the BRC-24 output reference."""
    _, result, size = fetch_verified_direct_route(config, chain_config, name, kind, send, origin,
                                                  compact_provenance=compact_provenance)
    return result, size


def fetch_verified_direct_route(config, chain_config, name, kind, send, origin, *, compact_provenance=None):
    """Return the portable route alongside its locally verified result."""
    label, _ = direct_query(name, kind)
    view = chain_config["view"]
    reply = send(origin, _question(label, view["target"], view["height"], "route",
                                   authority_profile=DIRECT_PROFILE, name=name, kind=kind))
    payload = _one(reply)
    pins = compact_provenance if is_compact_delegation(payload) else None
    result = direct_verify(config, chain_config, name, kind, payload, compact_provenance=pins)
    if (result["target"], result["height"]) != (view["target"], view["height"]):
        raise ValueError("direct evidence differs from the approved target")
    if result["status"] not in {"record", "record_absent", "expired", "unsupported", "signed"}:
        raise ValueError("direct evidence did not establish an answer")
    _one(reply, result["lease"]["lease_outpoint"])
    return payload, result, reply.get("responseBytes")


def direct_compact_route(config, chain_config, name, kind, send, origin, pins):
    """Fetch the compact application answer without BRC-24 output hydration."""
    view = chain_config["view"]
    question = {"service": COMPACT_SERVICE, "query": {
        "name": name, "kind": kind, "target": view["target"], "height": view["height"],
        "root_outpoint": chain_config["root_outpoint"], "chain": chain_config["chain"], "rules": chain_config["rules"],
    }}
    reply = send(origin, question)
    if type(reply) is not dict or reply.get("compactProof") is None:
        raise ValueError("Overlay does not have compact evidence for the requested view and key")
    result = direct_verify(config, chain_config, name, kind, reply["compactProof"], compact_provenance=pins)
    if result["status"] not in {"record", "record_absent", "expired", "unsupported"}:
        raise ValueError("compact evidence did not establish an answer")
    return result, reply.get("responseBytes")


def _fixed_slot_route(chain_config, domain, send, origin, ns_cache):
    view = chain_config["view"]
    target, height = view["target"], view["height"]
    reply = send(origin, _question(domain, target, height, "route"))
    evidence = _one(reply)
    head = verify_fixed_slot_authority(chain_config, domain, evidence["route"], target=target, height=height)
    _one(reply, head.context["outpoint"])
    discovery = None
    if ns_cache is not None:
        wasm = SimpleNamespace(manifest=chain_config["manifest"], manifest_sha256=chain_config["manifest_sha256"])
        nameservers = ns_cache.verify_and_store(wasm, head, evidence["index_proof"])
        discovery = DiscoveryResult(nameservers, origin)
    return head, evidence["index_proof"], reply["responseBytes"], discovery


def fixed_slot_bootstrap(chain_config, domain, send, origin, *, ns_cache=None):
    """Get proof bytes from a peer, anchored to the caller's preselected regtest view."""
    head, index_proof, size, _ = _fixed_slot_route(chain_config, domain, send, origin, ns_cache)
    return head, index_proof, size


def _call(send, origin, authority, operation, **details):
    if getattr(authority, "rules", None) == DIRECT_RULES:
        details["authority_profile"] = DIRECT_PROFILE
    request = _question(authority.domain, authority.target, authority.height, operation, **details)
    reply = send(origin, request)
    return _one(reply, authority.context["outpoint"]), reply["responseBytes"]


def _signed_record_packet(context):
    packet = context.get("packet") if type(context) is dict else None
    if type(packet) is not dict or set(packet) != {"authorization", "snapshot", "proof"}:
        raise ValueError("signed record evidence required by the authenticated policy")
    return packet


def _ref(value, authority):
    encoded = json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("ascii")
    reference = ArchiveRef.decode(encoded)
    if (reference.domain, reference.target, reference.height) != (authority.domain, authority.target, authority.height):
        raise ValueError("archive reference belongs to a different Zone or view")
    return reference


def reconcile(local, send, origin):
    """Pull one peer's exact archive reference, then independently verify and import it."""
    authority = local.authority
    inventory, inventory_bytes = _call(send, origin, authority, "inventory")
    reference = _ref(inventory["reference"], authority)
    previous = local.run("inventory", {})
    known = previous.get("reference")
    if known == inventory["reference"]:
        return {"status": "duplicate", "sequence": reference.sequence, "inventory_bytes": inventory_bytes,
                "archive_bytes": 0}
    if known is not None and known["scope"] == reference.scope and known["sequence"] > reference.sequence:
        return {"status": "older_offer", "sequence": reference.sequence, "inventory_bytes": inventory_bytes,
                "archive_bytes": 0}
    archive, archive_bytes = _call(send, origin, authority, "archive", digest=reference.object_digest, size=reference.size)
    result = local.run("import", {"archive": archive["archive"], "reference": inventory["reference"]})
    return {"status": result["status"], "sequence": reference.sequence, "inventory_bytes": inventory_bytes,
            "archive_bytes": archive_bytes}


@dataclass(frozen=True)
class OnchainRecord:
    value: str | None

    @property
    def outcome(self):
        return "record_absent" if self.value is None else "record"


def _record_providers(config, authority, send, allowed_origins, ns_cache, overlay_lookup, discovery):
    def fetch_index(origin, head):
        evidence, _ = _call(send, origin, head, "route")
        return evidence["index_proof"]

    hints = None

    def scoped_hints(question):
        nonlocal hints
        if hints is None:
            # Keep the bootstrap and record loops to one discovery attempt.
            hints = {"type": "output-list", "outputs": []}
            response = overlay_lookup(question)
            if isinstance(response, dict):
                hints = response
        return hints

    lookup_hints = scoped_hints if overlay_lookup is not None else None
    found = discovery
    if found is None:
        found = discover_ns(config, authority, cache=ns_cache, allowed_origins=allowed_origins,
                            fetch_index=fetch_index, overlay_lookup=lookup_hints)
    return found, provider_candidates(authority, allowed_origins, nameservers=found.nameservers,
                                      overlay_lookup=lookup_hints)


def resolve_record(config, authority, name, kind, *, send, allowed_origins, ns_cache, watermarks,
                   time_low, time_high, overlay_lookup=None, compare_all=False, discovery=None):
    """Collect verified candidates without admitting a watermark.

    send(origin, question) may be an SDK call or an authenticated service
    adapter. Its results carry evidence only. The authority and UTC interval
    are independent of this transport, including for a paid request.
    """
    key = record_key(authority.domain, name, kind)
    signed = authority.policy_value is not None
    found, providers = _record_providers(config, authority, send, allowed_origins, ns_cache, overlay_lookup, discovery)
    trace, verified = [], []
    for provider in providers:
        item = {"origin": provider.origin, "discovery": provider.discovery}
        try:
            context, size = _call(send, provider.origin, authority, "record", name=name, kind=kind)
            item["bytes"] = size
            if type(context) is not dict:
                raise ValueError("expected a record evidence object")
            if signed:
                packet = _signed_record_packet(context)
                answer = check_signed_lookup(config, authority, name, kind, **packet,
                                             time_low=time_low, time_high=time_high)
            else:
                if set(context) != {"status", "proof"} or context["status"] != "ready":
                    raise ValueError("on-chain record proof required after authenticated policy non-membership")
                checked = _wasm(config, "verify_zone_record", root=authority.zone_root, key=key, proof=context["proof"])
                answer = OnchainRecord(record_opening_value(checked))
        except ERRORS as error:
            item.update(status="unavailable", reason=str(error)[:256])
        else:
            verified.append(answer)
            item["status"] = "verified"
            if signed:
                item["sequence"] = answer.sequence
        trace.append(item)
        if verified and not compare_all:
            if signed:
                mark = watermarks.lookup(answer.scope)
                # A previously seen higher/conflicted snapshot cannot be used;
                # keep trying other sources without mutating the watermark.
                if mark is not None and (answer.sequence < mark.sequence or
                        (answer.sequence == mark.sequence and (mark.conflicted or answer.digest != mark.digest))):
                    continue
            break
    answer = None if signed else next(iter(verified), None)
    return {"status": answer.outcome if answer else "evidence_unavailable",
            "answer": answer, "candidates": tuple(verified) if signed else (),
            "nameservers": found.nameservers, "ns_source": found.source, "sources": trace}


def resolve_dns_record(config, authority, name, kind, *, send, allowed_origins, ns_cache,
                       overlay_lookup=None, compare_all=False, discovery=None):
    """Fetch DNS/1 evidence scoped to an already authenticated on-chain Lease."""
    relative = dns_relative_name(authority.domain, name, kind)
    if authority.policy_value is not None or kind not in DNS_KINDS:
        return {"status": "unsupported", "sources": []}
    found, providers = _record_providers(config, authority, send, allowed_origins, ns_cache, overlay_lookup, discovery)
    answer, trace = None, []
    lease = authority.lease_head()
    for provider in providers:
        item = {"origin": provider.origin, "discovery": provider.discovery}
        try:
            context, size = _call(send, provider.origin, authority, "dns_record", name=name, kind=kind)
            item["bytes"] = size
            if type(context) is not dict or set(context) != {"status", "proof"} or context["status"] != "ready":
                raise ValueError("expected an on-chain DNS/1 proof")
            checked = _wasm(config, "verify_dns_zone", authority=lease, relative=relative, kind=kind, proof=context["proof"])
            if checked["status"] == "evidence_unavailable":
                raise ValueError("incomplete DNS/1 proof")
        except ERRORS as error:
            item.update(status="unavailable", reason=str(error)[:256])
        else:
            item["status"] = "verified"
            if answer is None:
                answer = checked
        trace.append(item)
        if answer is not None and not compare_all:
            break
    if answer is None:
        answer = {"status": "evidence_unavailable"}
    elif answer["status"] == "delegated":
        # The current route can verify the cut but cannot follow another Lease.
        answer = {"status": "evidence_unavailable", "delegation": answer["cut"]}
    return {**answer, "ns_source": found.source, "sources": trace}
