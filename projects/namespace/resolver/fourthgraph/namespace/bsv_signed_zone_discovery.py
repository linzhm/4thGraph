"""Discover configured proof providers without elevating hints to nameservers.

Official origins come from the exact apex YNSINDEX opening under an already
authenticated ordinary child Lease. BRC-24 output contexts may order other
configured proof providers. This module performs no HTTP, SLAP token decoding,
or implicit connections to origins named by the Zone or an Overlay host.
"""

from collections import OrderedDict
from dataclasses import dataclass
from http.client import HTTPException
import json
import re
from time import monotonic
from threading import RLock, local
from urllib.parse import urlsplit

from bsv_offchain_authority import Authority
from bsv_zone_io import record_opening_value, wasm_state as _wasm


INDEX_KEY = {"relative": "@", "kind": "YNSINDEX"}
OVERLAY_SERVICE = "ls_yns_index"
MAX_ORIGINS = 4
MAX_ORIGIN_BYTES = 255
MAX_INDEX_BYTES = 1100
MAX_HINT_CONTEXT_BYTES = 300
MAX_OVERLAY_OUTPUTS = 32
MAX_CONFIGURED_PROVIDERS = 64
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
HASH = re.compile(r"[0-9a-f]{64}")


def _origin(value):
    if type(value) is not str or not value.isascii() or not 0 < len(value) <= MAX_ORIGIN_BYTES:
        raise ValueError("expected a bounded canonical HTTPS origin")
    parsed = urlsplit(value)
    host, port = parsed.hostname, parsed.port
    labels = host.split(".") if host else ()
    if (parsed.scheme != "https" or len(labels) < 2 or len(host) > 253 or labels[-1].isdigit()
            or not all(LABEL.fullmatch(label) for label in labels) or port == 0):
        raise ValueError("invalid nameserver origin")
    normalized = f"https://{host}" if port in (None, 443) else f"https://{host}:{port}"
    if normalized != value:
        raise ValueError("expected a canonical HTTPS origin without URL components")
    return normalized


def format_ynsindex(origins):
    """Encode the canonical v1 YNSINDEX value committed to the on-chain Zone."""
    if not isinstance(origins, (tuple, list)) or not 1 <= len(origins) <= MAX_ORIGINS:
        raise ValueError("YNSINDEX requires one to four HTTPS origins")
    endpoints = [_origin(value) for value in origins]
    if len(set(endpoints)) != len(endpoints):
        raise ValueError("duplicate YNSINDEX origin")
    return json.dumps({"v": 1, "endpoints": endpoints}, separators=(",", ":"), ensure_ascii=True)


def parse_ynsindex(value):
    if type(value) is not str or not value.isascii() or not 0 < len(value) <= MAX_INDEX_BYTES:
        raise ValueError("invalid YNSINDEX record encoding")
    body = json.loads(value)
    if (type(body) is not dict or set(body) != {"v", "endpoints"} or type(body["v"]) is not int or body["v"] != 1
            or format_ynsindex(body["endpoints"]) != value):
        raise ValueError("noncanonical YNSINDEX record")
    return tuple(body["endpoints"])


def _check_authority(authority):
    if (not isinstance(authority, Authority) or type(authority.target) is not str or not HASH.fullmatch(authority.target)
            or type(authority.zone_root) is not str or not HASH.fullmatch(authority.zone_root)
            or type(authority.height) is not int or type(authority.effective_expiry_height) is not int
            or not 0 <= authority.height < authority.effective_expiry_height <= 0xffffffff):
        raise ValueError("expected current delegated authority at the independently selected view")


class NSCache:
    """Cache exact authenticated authorities. None is miss, () proves absence."""

    def __init__(self, *, ttl=300, max_entries=128, clock=monotonic):
        if type(ttl) is not int or not 0 <= ttl <= 86400 or type(max_entries) is not int or max_entries < 1:
            raise ValueError("invalid nameserver cache limits")
        self._ttl = ttl
        self._max_entries = max_entries
        self._clock = clock
        self._entries = OrderedDict()
        self._lock = RLock()
        self._generation = 0
        self._clock_state = local()

    def _check_clock_reentry(self):
        if getattr(self._clock_state, 'active', False):
            self._clock_state.violation = True
            raise RuntimeError("nameserver cache clock cannot re-enter the cache")

    def _now(self):
        self._check_clock_reentry()
        self._clock_state.active = True
        self._clock_state.violation = False
        try:
            now = self._clock()
            if self._clock_state.violation:
                raise RuntimeError("nameserver cache clock cannot re-enter the cache")
            return now
        finally:
            self._clock_state.active = False

    def get(self, authority):
        _check_authority(authority)
        # Authority is the immutable verifier result, includes the exact block
        # hash/height, both controlling outpoints, Zone root and effective expiry.
        with self._lock:
            self._check_clock_reentry()
            item = self._entries.get(authority)
            if item is None:
                return None
            deadline, nameservers = item
            generation = self._generation
        now = self._now()
        with self._lock:
            if self._generation != generation or self._entries.get(authority) is not item:
                return None
            if now >= deadline:
                del self._entries[authority]
                return None
            self._entries.move_to_end(authority)
            return nameservers

    def verify_and_store(self, config, authority, proof):
        _check_authority(authority)
        with self._lock:
            self._check_clock_reentry()
            generation = self._generation
        opened = _wasm(config, "verify_zone_record", root=authority.zone_root, key=dict(INDEX_KEY), proof=proof)
        value = record_opening_value(opened)
        nameservers = () if value is None else parse_ynsindex(value)
        now = self._now() if self._ttl else None
        with self._lock:
            self._check_clock_reentry()
            # A verified spend/invalidation during WASM must not be undone by
            # this older in-flight proof. No verification runs under the lock.
            if self._ttl and generation == self._generation:
                self._entries[authority] = (now + self._ttl, nameservers)
                self._entries.move_to_end(authority)
                while len(self._entries) > self._max_entries:
                    self._entries.popitem(last=False)
        return nameservers

    def invalidate_outpoint(self, outpoint):
        """Discard heads affected by a locally verified spend or invalidation."""
        with self._lock:
            self._check_clock_reentry()
            self._generation += 1
            for authority in tuple(self._entries):
                if outpoint in (authority.control_outpoint, authority.parent_outpoint):
                    del self._entries[authority]


def overlay_query(authority):
    """BRC-24 lookup question. The service name and query are YNS local choices."""
    _check_authority(authority)
    return {"service": OVERLAY_SERVICE,
            "query": {"domain": authority.domain, "network": authority.chain,
                      "namespace_root": authority.context["namespace_root"], "target": authority.target,
                      "height": authority.height, "outpoint": authority.context["outpoint"],
                      "zone_root": authority.zone_root}}


def overlay_origins(answer):
    """Read only origin hints in BRC-24 JSON output-list context bytes.

    Context uses the YNS service's {"origin": "https://host.example"} schema.
    The callback may decode compact BRC-24 into the JSON shape. The BEEF and
    outputIndex carry no authority here, even if the transport validates them.
    """
    if type(answer) is not dict or answer.get("type") != "output-list":
        return ()
    outputs = answer.get("outputs")
    if type(outputs) is not list or len(outputs) > MAX_OVERLAY_OUTPUTS:
        return ()
    result = []
    for output in outputs:
        if type(output) is not dict:
            continue
        context = output.get("context")
        if (type(context) is not list or not 0 < len(context) <= MAX_HINT_CONTEXT_BYTES
                or any(type(byte) is not int or not 0 <= byte <= 255 for byte in context)):
            continue
        try:
            decoded = json.loads(bytes(context).decode("ascii"))
            if type(decoded) is dict and set(decoded) == {"origin"}:
                result.append(_origin(decoded["origin"]))
        except (UnicodeError, ValueError):
            continue
    return tuple(dict.fromkeys(result))


@dataclass(frozen=True)
class Provider:
    origin: str
    role: str
    discovery: str


def configured_origins(origins):
    result = tuple(dict.fromkeys(_origin(origin) for origin in origins))
    if len(result) > MAX_CONFIGURED_PROVIDERS:
        raise ValueError("too many configured proof providers")
    return result


def provider_candidates(authority, allowed_origins, *, cache=None, overlay_lookup=None, nameservers=None):
    """Yield allowed official providers first. Ask Overlay only on fallback."""
    _check_authority(authority)
    allowed = configured_origins(allowed_origins)
    tried = set()
    if nameservers is None:
        nameservers = (cache.get(authority) or ()) if cache is not None else ()
    for origin in nameservers:
        if origin in allowed:
            tried.add(origin)
            yield Provider(origin, "official", "ynsindex")
    if overlay_lookup is not None and len(tried) < len(allowed):
        try:
            hints = overlay_origins(overlay_lookup(overlay_query(authority)))
        except (OSError, HTTPException, ValueError):
            hints = ()
        for origin in hints:
            if origin in allowed and origin not in tried:
                tried.add(origin)
                yield Provider(origin, "replica", "overlay")
    for origin in allowed:
        if origin not in tried:
            yield Provider(origin, "replica", "configured")


@dataclass(frozen=True)
class DiscoveryResult:
    nameservers: tuple[str, ...] | None
    source: str | None
    errors: tuple[tuple[str, str], ...] = ()


def discover_ns(config, authority, *, cache, allowed_origins, fetch_index, overlay_lookup=None):
    """Discover an exact YNSINDEX policy opening using caller-owned transport.

    fetch_index(origin, authority) returns only a Zone opening. The selected
    chain view and authenticated child head remain the caller's local inputs.
    """
    exact = cache.get(authority)
    if exact is not None:
        return DiscoveryResult(exact, "cache")
    errors = []
    for provider in provider_candidates(authority, allowed_origins, overlay_lookup=overlay_lookup):
        try:
            proof = fetch_index(provider.origin, authority)
            nameservers = cache.verify_and_store(config, authority, proof)
        except (OSError, HTTPException, ValueError, KeyError, TypeError) as error:
            errors.append((provider.origin, str(error)[:256]))
            continue
        return DiscoveryResult(nameservers, provider.origin, tuple(errors))
    return DiscoveryResult(None, None, tuple(errors))
