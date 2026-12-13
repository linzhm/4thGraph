"""YNS resolution seam for a host-owned MOSAIC Resource or a local client."""

from copy import deepcopy
from collections import OrderedDict
from contextlib import contextmanager
from hashlib import sha256
from math import floor
from threading import RLock

from bsv_direct_compact import COMPACT_QUERY, CompactProvenance
from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES, direct_query, direct_signed_authority
from bsv_offchain_resolution import SignedLookupCache, query_id, record_key
from bsv_signed_overlay_client import (
    ERRORS, _fixed_slot_route, direct_compact_route, direct_route, resolve_dns_record, resolve_record,
)
from bsv_signed_zone_discovery import DiscoveryResult, configured_origins
from bsv_zone_io import check_dns_query, check_query, json_bytes
from yns_cache import LookupCache, View
from bsv_online_admission import admit_candidates, authority_binding
from yns_online_policy import OnlinePolicy, OnlinePolicyError, ViewBinding, ViewTicket


class YnsClient:
    """Resolve a name via a host-selected view and host-authorized lookup transport.

    The request contains no origin, chain view, payment or time selection.
    The host supplies its local chain approval or authenticated Authority, and its UTC interval.
    The send function can invoke a free lookup or a host-authorized paid
    service. Both paths must return the same independently verifiable evidence.
    """

    def __init__(self, config, *, send, allowed_origins, ns_cache, watermarks, cache_policy, online_policy,
                 overlay_lookup=None, compact_provenance=None):
        if not isinstance(online_policy, OnlinePolicy):
            raise ValueError("expected a host online policy")
        self.config = config
        self.send = send
        self.allowed_origins = configured_origins(allowed_origins)
        self.ns_cache = ns_cache
        self.watermarks = watermarks
        self.cache_policy = cache_policy
        self.overlay_lookup = overlay_lookup
        if compact_provenance is not None and not isinstance(compact_provenance, CompactProvenance):
            raise ValueError("expected host-approved compact provenance pins")
        self._compact_provenance = compact_provenance
        # Both cache types use only the bound policy ticket's monotonic clock.
        self._online_lock = RLock()
        self._online_policy = online_policy
        self._online_guarding = False
        self._online_epoch = 0
        self._online_authority = None
        self._online_direct_authorities = OrderedDict()
        self._online_ticket = None
        self._online_cache = None
        self._online_onchain_cache = None
        self._online_onchain_authorities = {}
        self._online_onchain_keys = OrderedDict()
        self._online_keys = OrderedDict()
        self._online_limit = 128

    def resolve(self, request, *, authority=None, chain_config=None, _expected_ticket=None):
        """Resolve against a host-approved view with guarded signed admission.

        The trusted host controls the policy and the actual chain selector; every
        resolver and watermark writer in this host must share the same policy.
        A caller must not expose policy, Authority or chain_config as untrusted
        input. `refresh` or `compare_sources` bypasses cached record answers.
        `profile: dns/1` requests a verified record set or DNS denial.
        """
        if (type(request) is not dict or set(request) - {"name", "kind", "compare_sources", "refresh", "profile"}
                or not {"name", "kind"} <= set(request)
                or any(type(request.get(k, False)) is not bool for k in ("compare_sources", "refresh"))
                or ("profile" in request and request["profile"] != "dns/1")):
            raise ValueError("expected a name, type and optional DNS/1 profile or lookup flags")
        if (authority is None) == (chain_config is None):
            raise ValueError("supply the local chain configuration or the already verified authority")
        name, kind = request["name"], request["kind"]
        policy = self._online_policy
        dns = request.get("profile") == "dns/1"
        # The host owns these inputs; copy to avoid mutation while transport runs.
        authority, chain_config = deepcopy(authority), deepcopy(chain_config)
        direct = chain_config is not None and chain_config.get("profile") == DIRECT_PROFILE
        if chain_config is not None and "profile" in chain_config and not direct:
            raise ValueError("unsupported authority profile")
        if direct:
            direct_query(name, kind)
            if chain_config["rules"] != DIRECT_RULES:
                raise ValueError("unexpected direct auction rules")
        else:
            (check_dns_query if dns else check_query)(name, kind)
        if authority is not None:
            binding = authority_binding(authority)
        else:
            view, root = chain_config["view"], chain_config["root_outpoint"]
            binding = ViewBinding(chain_config["chain"], root["txid"], root["vout"], chain_config["rules"],
                                  view["target"], view["height"])
        with self._online_lock:
            epoch = self._online_epoch
        ticket, (low, high), started = policy.begin_timed(binding)
        # A host adapter may bind the exact approval it used to obtain this
        # view. A same-hash reapproval by another coordinator must not elevate
        # a snapshot assembled under the previous approval.
        if _expected_ticket is not None and (type(_expected_ticket) is not ViewTicket or ticket != _expected_ticket):
            raise OnlinePolicyError('selected view approval changed before resolution')
        force = request.get("refresh", False) or request.get("compare_sources", False)
        if direct:
            return self._resolve_direct(request, chain_config, ticket, epoch, started, (low, high), force)
        discovery, failures = None, []
        apex = ".".join(name.split(".")[-2:])
        if authority is None and not force:
            with self._online_lock:
                remembered = self._online_authority
                if (epoch == self._online_epoch and remembered is not None
                        and remembered[:3] == (apex, chain_config, ticket)):
                    authority = remembered[3]
        if authority is None:
            for origin in self.allowed_origins:
                try:
                    authority, _, _, discovery = _fixed_slot_route(chain_config, apex, self.send, origin, self.ns_cache)
                    if authority_binding(authority) != binding:
                        raise ValueError("route authority differs from approved view")
                except ERRORS as error:
                    authority = None
                    failures.append({"origin": origin, "status": "unavailable", "reason": str(error)[:256]})
                    continue
                break
            if authority is None:
                policy.finish(ticket)
                failure = {"status": "evidence_unavailable", "target": binding.target, "height": binding.height,
                           "sources": failures}
                if dns:
                    failure.update(profile="dns/1", name=name, kind=kind, ttl=0)
                return failure
        if dns:
            answer = resolve_dns_record(self.config, authority, name, kind, send=self.send,
                allowed_origins=self.allowed_origins, ns_cache=self.ns_cache, overlay_lookup=self.overlay_lookup,
                discovery=discovery, compare_all=request.get("compare_sources", False))

            def finish_dns(result, recheck):
                with self._host_section(epoch):
                    _, finished, remaining = recheck()
                    self._check_online_epoch(epoch)
                    ttl = 0
                    if "rrset" in result:
                        deadline = started + min(result["rrset"]["ttl"], self.cache_policy.record_ttl,
                                                 self.cache_policy.max_age)
                        ttl = max(0, floor(min(deadline - finished, remaining)))
                    if chain_config is not None:
                        self._online_authority = (apex, chain_config, ticket, authority)
                    return {**result, "profile": "dns/1", "name": name, "kind": kind, "ttl": ttl,
                            "target": authority.target, "height": authority.height,
                            "control_outpoint": authority.control_outpoint}

            return policy.run_readonly(ticket, lambda: answer, finalize=finish_dns)
        record_key(authority.domain, name, kind)
        key = query_id(authority, name, kind)
        view = View(authority.target, authority.height)
        if authority.policy_value is not None:
            def read_records(compare_all):
                return resolve_record(self.config, authority, name, kind, send=self.send,
                                      allowed_origins=self.allowed_origins, ns_cache=self.ns_cache,
                                      watermarks=self.watermarks, time_low=low, time_high=high,
                                      overlay_lookup=self.overlay_lookup, compare_all=compare_all, discovery=discovery)

            def remember():
                if chain_config is not None:
                    self._online_authority = (apex, chain_config, ticket, authority)

            return self._resolve_signed(authority, key, ticket, epoch, started, force, read_records,
                                        compare_all=request.get("compare_sources", False), remember=remember)

        if not force:
            with self._online_lock:
                self._check_online_epoch(epoch)
                cache = self._online_onchain_cache if self._online_ticket == ticket else None
                entry = cache.peek(key) if cache is not None else None
                saved_authority = self._online_onchain_authorities.get(key)
            if entry is not None and saved_authority == authority:
                def finish_onchain_hit(_unused, recheck):
                    with self._host_section(epoch):
                        if (self._online_onchain_cache is not cache or self._online_ticket != ticket
                                or cache.peek(key) is not entry
                                or self._online_onchain_authorities.get(key) != authority):
                            return None
                        (_, _), finished, remaining = recheck()
                        self._check_online_epoch(epoch)
                        if (entry.view != view or entry.expire_at_height is None
                                or entry.expire_at_height <= view.height or finished >= entry.fresh_until
                                or entry.dependencies != frozenset((authority.parent_outpoint,
                                                                    authority.control_outpoint))):
                            return None
                        ttl = max(0, floor(min(entry.fresh_until - finished, remaining)))
                        self._online_onchain_keys.move_to_end(key)
                        return self._onchain_response(authority, name, kind, entry.outcome, entry.value, ttl,
                                                      "cache", [])
                hit = policy.run_readonly(ticket, lambda: None, finalize=finish_onchain_hit)
                if hit is not None:
                    return hit
        found = resolve_record(self.config, authority, name, kind, send=self.send,
                               allowed_origins=self.allowed_origins, ns_cache=self.ns_cache,
                               watermarks=self.watermarks, time_low=low, time_high=high,
                               overlay_lookup=self.overlay_lookup, compare_all=request.get("compare_sources", False),
                               discovery=discovery)
        answer = found["answer"]
        def finish_onchain(answer, recheck):
          with self._host_section(epoch):
            (_, _), finished, remaining = recheck()
            self._check_online_epoch(epoch)
            if answer is None:
                return {"status": "evidence_unavailable", "target": binding.target, "height": binding.height,
                        "sources": found["sources"]}
            limit = self.cache_policy.record_ttl if answer.outcome == "record" else self.cache_policy.absence_ttl
            deadline = started + min(limit, self.cache_policy.max_age)
            ttl = max(0, floor(min(deadline - finished, remaining)))
            if ttl > 0:
                self._ensure_online_ticket(ticket)
                self._online_onchain_cache.discard(key)
                self._online_onchain_cache.store_verified(key, view, answer.outcome, answer.value, ttl=limit,
                    verified_at=started, now=finished, expire_at_height=authority.effective_expiry_height,
                    dependencies=(authority.parent_outpoint, authority.control_outpoint))
                self._online_onchain_authorities[key] = authority
                self._online_onchain_keys[key] = None
                self._online_onchain_keys.move_to_end(key)
                while len(self._online_onchain_keys) > self._online_limit:
                    expired, _ = self._online_onchain_keys.popitem(last=False)
                    self._online_onchain_cache.discard(expired)
                    self._online_onchain_authorities.pop(expired, None)
                (_, _), finished, remaining = recheck()
                self._check_online_epoch(epoch)
                ttl = max(0, floor(min(deadline - finished, remaining)))
                if ttl == 0:
                    self._online_onchain_cache.discard(key)
                    self._online_onchain_authorities.pop(key, None)
                    self._online_onchain_keys.pop(key, None)
            if chain_config is not None:
                self._online_authority = (apex, chain_config, ticket, authority)
            return self._onchain_response(authority, name, kind, answer.outcome, answer.value, ttl,
                                          found["ns_source"], found["sources"])
        return policy.run_readonly(ticket, lambda: answer, finalize=finish_onchain)

    def _resolve_signed(self, authority, key, ticket, epoch, started, force, read_records, *, compare_all,
                        remember=None, route_sources=()):
        """Resolve a signed record under a verified Lease and the current ticket."""
        policy, binding = self._online_policy, ticket.binding
        view = View(authority.target, authority.height)
        if not force:
            with self._online_lock:
                self._check_online_epoch(epoch)
                cache = self._online_cache if self._online_ticket == ticket else None
                entry = cache.peek_online(key) if cache is not None else None
            if entry is not None and entry[0].authority == authority:
                def finish_hit(mark, recheck):
                    with self._host_section(epoch):
                        if self._online_cache is not cache or self._online_ticket != ticket:
                            return None
                        cached = cache.inspect_online(key, view, entry, mark=mark)
                        # Read time after cache and database access, including lock waits.
                        (final_low, final_high), finished, remaining = recheck()
                        self._check_online_epoch(epoch)
                        if cached is None:
                            return None
                        answer, deadline = cached
                        if (finished >= deadline
                                or not answer.not_before <= final_low <= final_high < answer.not_after):
                            return None
                        ttl = max(0, floor(min(deadline - finished, answer.not_after - final_high, remaining)))
                        self._online_keys.move_to_end(key)
                        return self._response(answer, ttl, "cache", [])

                hit = policy.run_readonly(ticket, lambda: self.watermarks.lookup(entry[0].scope),
                                          finalize=finish_hit)
                if hit is not None:
                    return hit

        found = read_records(compare_all)
        candidates = found["candidates"]
        if not candidates:
            policy.finish(ticket)
            return {"status": "evidence_unavailable", "target": binding.target, "height": binding.height,
                    "sources": [*route_sources, *found["sources"]]}

        def check_host():
            with self._online_lock:
                self._check_online_epoch(epoch)

        def admit_current(values):
            # Acquire policy and host before SQLite, preserving the admission lock order.
            return admit_candidates(policy, self.watermarks, ticket, values, check_host=check_host,
                                    host_lock=self._host_section(epoch))

        ordering, answer = admit_current(candidates)
        if ordering == "rollback" and not compare_all:
            # An independent lookup may advance the watermark after candidate collection.
            found = read_records(True)
            if found["candidates"]:
                ordering, answer = admit_current(found["candidates"])
        sources = [*route_sources, *found["sources"]]
        if answer is None:
            policy.finish(ticket)
            return {"status": ordering, "target": binding.target, "height": binding.height, "sources": sources}

        def finish_answer(mark, recheck):
            with self._host_section(epoch):
                (final_low, final_high), finished, remaining = recheck()
                self._check_online_epoch(epoch)
                if (mark is None or mark.conflicted
                        or (mark.sequence, mark.digest) != (answer.sequence, answer.digest)):
                    raise OnlinePolicyError("selected signed answer no longer matches the watermark")
                if not answer.not_before <= final_low <= final_high < answer.not_after:
                    raise OnlinePolicyError("signed answer expired before publication")
                limit = self.cache_policy.record_ttl if answer.outcome == "record" else self.cache_policy.absence_ttl
                deadline = started + min(answer.ttl, limit, self.cache_policy.max_age)
                ttl = max(0, floor(min(deadline - finished, answer.not_after - final_high, remaining)))
                if ttl > 0:
                    self._ensure_online_ticket(ticket)
                    self._online_cache.store_online(answer, started=started, now=finished, key=key)
                    self._online_keys[key] = None
                    self._online_keys.move_to_end(key)
                    while len(self._online_keys) > self._online_limit:
                        expired, _ = self._online_keys.popitem(last=False)
                        self._online_cache.discard(expired)
                    (final_low, final_high), finished, remaining = recheck()
                    self._check_online_epoch(epoch)
                    if not answer.not_before <= final_low <= final_high < answer.not_after:
                        raise OnlinePolicyError("signed answer expired before publication")
                    ttl = max(0, floor(min(deadline - finished, answer.not_after - final_high, remaining)))
                    if ttl == 0:
                        self._online_cache.discard(key)
                        self._online_keys.pop(key, None)
                if remember is not None:
                    remember()
                return self._response(answer, ttl, found["ns_source"], sources)

        return policy.run_readonly(ticket, lambda: self.watermarks.lookup(answer.scope), finalize=finish_answer)

    def _resolve_direct_signed(self, authority, key, request, ticket, epoch, started, time_bounds, force, sources):
        name, kind = request["name"], request["kind"]
        low, high = time_bounds

        def read_records(compare_all):
            return resolve_record(self.config, authority, name, kind, send=self.send,
                                  allowed_origins=self.allowed_origins, ns_cache=self.ns_cache,
                                  watermarks=self.watermarks, time_low=low, time_high=high,
                                  compare_all=compare_all, discovery=DiscoveryResult(None, "configured"))

        return self._resolve_signed(authority, key, ticket, epoch, started, force, read_records,
                                    compare_all=request.get("compare_sources", False), route_sources=sources)

    def _resolve_direct(self, request, chain_config, ticket, epoch, started, time_bounds, force):
        name, kind = request["name"], request["kind"]
        policy = self._online_policy
        binding = ticket.binding
        view = View(binding.target, binding.height)
        base = {"name": name, "kind": kind, "target": view.block, "height": view.height}

        def response(status, sources, *, point=None, value=None, ttl=0, ns_source="configured"):
            answer = {**base, "status": status, "ttl": ttl, "ns_source": ns_source, "sources": sources}
            if point is not None:
                answer["control_outpoint"] = point
            if status == "record":
                answer["value"] = value
            return answer

        if request.get("profile") == "dns/1":
            def finish_unsupported(_, recheck):
                with self._host_section(epoch):
                    recheck()
                    self._check_online_epoch(epoch)
                    return response("unsupported", [])
            return policy.run_readonly(ticket, lambda: None, finalize=finish_unsupported)

        # The ticket binds the root and exact target. Also key by the exact
        # host-approved header/count set and Zone verifier, and separate this
        # profile from the legacy on-chain reply cache entries.
        pins = self._compact_provenance
        compact = pins if (name, kind) == COMPACT_QUERY else None
        scope = {"chain": {**chain_config, "fourthgraph": str(chain_config["fourthgraph"])},
                 "zone_manifest_sha256": self.config.manifest_sha256}
        if pins is not None:
            scope["compact"] = {"host_sha256": pins.host_sha256, "image_id": pins.image_id}
        key = (DIRECT_PROFILE, sha256(json_bytes(scope)).digest(), name, kind)

        def finish_hit(_, recheck):
            with self._host_section(epoch):
                _, finished, remaining = recheck()
                self._check_online_epoch(epoch)
                if self._online_ticket != ticket:
                    return None
                entry = self._online_onchain_cache.peek(key)
                control = self._online_onchain_authorities.get(key)
                if (entry is None or entry.view != view or entry.expire_at_height <= view.height
                        or entry.fresh_until <= finished or control not in entry.dependencies):
                    return None
                ttl = max(0, floor(min(entry.fresh_until - finished, remaining)))
                self._online_onchain_keys.move_to_end(key)
                return response(entry.outcome, [], point=control,
                                value=entry.value, ttl=ttl, ns_source="cache")

        if not force:
            hit = policy.run_readonly(ticket, lambda: None, finalize=finish_hit)
            if hit is not None:
                return hit

        # A verified route is immutable in the exact approved view. Refreshing a
        # signed snapshot for this query only needs another record packet.
        with self._online_lock:
            self._check_online_epoch(epoch)
            known = self._online_direct_authorities.get(key) if self._online_ticket == ticket else None
            if known is not None:
                self._online_direct_authorities.move_to_end(key)
        if known is not None:
            return self._resolve_direct_signed(known, key, request, ticket, epoch, started, time_bounds, force, ())

        answer, sources, disagree = None, [], False
        signed_authority = None
        for origin in self.allowed_origins:
            row = {"origin": origin}
            sources.append(row)
            try:
                if compact is None:
                    result, size = direct_route(self.config, chain_config, name, kind, self.send, origin,
                                                compact_provenance=pins)
                else:
                    result, size = direct_compact_route(self.config, chain_config, name, kind, self.send, origin, compact)
                candidate_authority = None
                if result["status"] == "signed":
                    candidate_authority = direct_signed_authority(result)
                    if authority_binding(candidate_authority) != binding:
                        raise ValueError("signed route authority differs from approved view")
            except ERRORS as error:
                row.update(status="unavailable", reason=str(error)[:256])
            else:
                row.update(status="verified", bytes=size)
                if answer is None:
                    answer = result
                    signed_authority = candidate_authority
                elif answer != result:
                    disagree = True
                if not request.get("compare_sources", False):
                    break

        if signed_authority is not None and not disagree:
            def remember_direct(_, recheck):
                with self._host_section(epoch):
                    recheck()
                    self._check_online_epoch(epoch)
                    self._ensure_online_ticket(ticket)
                    self._online_direct_authorities[key] = signed_authority
                    self._online_direct_authorities.move_to_end(key)
                    while len(self._online_direct_authorities) > self._online_limit:
                        self._online_direct_authorities.popitem(last=False)

            policy.run_readonly(ticket, lambda: None, finalize=remember_direct)
            return self._resolve_direct_signed(signed_authority, key, request, ticket, epoch, started, time_bounds,
                                               force, sources)

        def finish_direct(result, recheck):
            with self._host_section(epoch):
                _, finished, remaining = recheck()
                self._check_online_epoch(epoch)
                if result is None or disagree:
                    return response("evidence_unavailable", sources)
                status, value = result["status"], result.get("value")
                outpoint = result["lease"]["lease_outpoint"]
                point = f"{outpoint['txid']}:{outpoint['vout']}"
                ttl = 0
                if status in {"record", "record_absent"}:
                    limit = self.cache_policy.record_ttl if status == "record" else self.cache_policy.absence_ttl
                    deadline = started + min(limit, self.cache_policy.max_age)
                    ttl = max(0, floor(min(deadline - finished, remaining)))
                    if ttl > 0:
                        self._ensure_online_ticket(ticket)
                        self._online_onchain_cache.discard(key)
                        dependencies = [point]
                        if parent := result.get("parent_lease"):
                            parent_point = parent["lease_outpoint"]
                            dependencies.append(f"{parent_point['txid']}:{parent_point['vout']}")
                        self._online_onchain_cache.store_verified(key, view, status, value, ttl=limit,
                            verified_at=started, now=finished,
                            expire_at_height=result.get("effective_expiry_height", result["lease"]["expiry_height"]),
                            dependencies=dependencies)
                        self._online_onchain_authorities[key] = point
                        self._online_onchain_keys[key] = None
                        self._online_onchain_keys.move_to_end(key)
                        while len(self._online_onchain_keys) > self._online_limit:
                            expired, _ = self._online_onchain_keys.popitem(last=False)
                            self._online_onchain_cache.discard(expired)
                            self._online_onchain_authorities.pop(expired, None)
                return response(status, sources, point=point, value=value, ttl=ttl)

        return policy.run_readonly(ticket, lambda: answer, finalize=finish_direct)

    @staticmethod
    def _onchain_response(authority, name, kind, status, value, ttl, ns_source, sources):
        return {"status": status, "name": name, "kind": kind, "value": value, "target": authority.target,
                "height": authority.height, "control_outpoint": authority.control_outpoint,
                "ttl": ttl, "ns_source": ns_source, "sources": sources}

    @staticmethod
    def _response(answer, ttl, ns_source, sources):
        authority = answer.authority
        return {"status": answer.outcome, "name": answer.name, "kind": answer.kind, "value": answer.value,
                "target": authority.target, "height": authority.height, "control_outpoint": authority.control_outpoint,
                "sequence": answer.sequence, "snapshot_digest": answer.digest, "not_after": answer.not_after,
                "ttl": ttl, "ns_source": ns_source, "sources": sources}

    def _check_online_epoch(self, epoch):
        if epoch != self._online_epoch:
            raise OnlinePolicyError("authority invalidated during lookup")

    def _ensure_online_ticket(self, ticket):
        """Create both bounded caches for a newly approved policy generation."""
        if self._online_ticket != ticket:
            self._online_cache = SignedLookupCache(self.cache_policy, self.watermarks)
            self._online_direct_authorities.clear()
            self._online_onchain_cache = LookupCache(self.cache_policy)
            self._online_onchain_authorities.clear()
            self._online_onchain_keys.clear()
            self._online_keys.clear()
            self._online_ticket = ticket

    @contextmanager
    def _host_section(self, epoch):
        # Only enter after acquiring the shared policy lock. Reentrant host
        # callbacks may invalidate, but cannot call back across other locks.
        with self._online_lock:
            self._check_online_epoch(epoch)
            if self._online_guarding:
                self._online_epoch += 1
                raise OnlinePolicyError("online admission re-entered the client")
            self._online_guarding = True
            try:
                yield
            finally:
                self._online_guarding = False

    def invalidate_outpoint(self, outpoint):
        with self._online_lock:
            # Abort all in-flight online lookups; this is conservative if the
            # invalidated point belongs to an unrelated cached namespace.
            self._online_epoch += 1
            self._online_authority = self._online_ticket = self._online_cache = None
            self._online_direct_authorities.clear()
            self._online_keys.clear()
            self._online_onchain_cache = None
            self._online_onchain_authorities.clear()
            self._online_onchain_keys.clear()
            # Avoid policy/NS callbacks re-entering other locks in the reverse
            # order. The generation increment forces the outer operation to fail.
            if self._online_guarding:
                raise OnlinePolicyError("cannot invalidate during an online admission callback")
            policy = self._online_policy
        # A shared policy revocation invalidates tickets of every bound client.
        # The host must freshly approve a view before any can answer again.
        policy.revoke()
        self.ns_cache.invalidate_outpoint(outpoint)
