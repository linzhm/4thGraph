#!/usr/bin/env python3
"""Sign, resolve, and import ordinary delegated signed Zones."""

from argparse import ArgumentParser
from dataclasses import dataclass, replace
from pathlib import Path
import sqlite3
import sys
from threading import RLock
from time import monotonic
from types import SimpleNamespace

from bsv_zone_io import (
    MAX_ZONE_BYTES, check_query as _check_query, decode as _decode, json_bytes as _json_bytes,
    read_bounded as _read, record_opening_value, save_atomic as _save, wasm_state as _wasm,
)
from bsv_offchain_authority import Authority, verify_authority, verify_fixed_slot_authority, verify_legacy_record
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from yns_cache import LookupCache, Query, View
from yns_offchain_signer import SnapshotSigner
from yns_offchain_watermark import SnapshotWatermarks, signed_cache_ttl
from yns_offchain_wire import (
    SignedZoneTimeError, compressed_public_key, parse_policy, public_key_hash160,
    sign_authorization, sign_snapshot, verify_signed_zone,
)


class SnapshotSequenceError(ValueError):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def record_key(domain, name, kind):
    _check_query(name, kind)
    if name == domain:
        relative = "@"
    elif name.count(".") == 2 and name.endswith("." + domain):
        relative = name.split(".", 1)[0]
    else:
        raise ValueError("requested record is outside the authenticated signed Zone")
    if kind.startswith("YNS"):
        raise ValueError("reserved records require on-chain Zone verification")
    return {"relative": relative, "kind": kind}


def _records_root(config, domain, records, policy):
    if not isinstance(records, list) or len(_json_bytes(records)) > MAX_ZONE_BYTES:
        raise ValueError("expected a bounded complete signed Zone record array")
    for record in records:
        if not isinstance(record, dict) or set(record) != {"key", "value"} or not isinstance(record["key"], dict):
            raise ValueError("invalid signed Zone record")
        key = record["key"]
        if set(key) != {"relative", "kind"} or key["kind"] not in policy["record_types"]:
            raise ValueError("record outside the signed Zone policy")
        if not isinstance(key["relative"], str):
            raise ValueError("invalid relative record name")
        name = domain if key["relative"] == "@" else f"{key['relative']}.{domain}"
        if record_key(domain, name, key["kind"]) != key:
            raise ValueError("invalid signed Zone record key")
    return _wasm(config, "zone_root", records=records)["zone"]


def sign_records(config, domain, policy_value, authorization, records, *, sequence, not_before,
                 not_after, ttl, agent_key):
    root = _records_root(config, domain, records, parse_policy(policy_value))
    return sign_snapshot(authorization, zone_root=root, sequence=sequence, not_before=not_before,
                         not_after=not_after, ttl=ttl, agent_key=agent_key)


def prove_record(config, domain, name, kind, records):
    if not isinstance(records, list) or len(_json_bytes(records)) > MAX_ZONE_BYTES:
        raise ValueError("expected a bounded complete signed Zone record array")
    return _wasm(config, "prove_zone_record", records=records, key=record_key(domain, name, kind))


def _authenticate(authority, authorization, snapshot, *, time_low, time_high, kind):
    if authority.policy_value is None:
        raise ValueError("signed Zone requires an authenticated on-chain policy")
    return verify_signed_zone(authority.policy_value, authority.context, authority.owner_hash160,
                              authorization, snapshot, time_low=time_low, time_high=time_high, kind=kind)


def _admit(watermarks, checked):
    status = watermarks.observe(checked["scope"], checked["sequence"], checked["snapshot_digest"])
    if status == "rollback":
        raise SnapshotSequenceError(status, "signed Zone snapshot is older than the last verified sequence")
    if status == "conflict":
        raise SnapshotSequenceError(status, "signed Zone snapshot conflicts at the same sequence")
    return status


def check_archive(config, authority, *, authorization, snapshot, records, time_low, time_high):
    """Authenticate a full archive without changing a resolver or publisher's state."""
    if authority.policy_value is None:
        raise ValueError("signed Zone requires an authenticated on-chain policy")
    policy = parse_policy(authority.policy_value)
    checked = _authenticate(authority, authorization, snapshot, time_low=time_low, time_high=time_high,
                            kind=policy["record_types"][0])
    if _records_root(config, authority.domain, records, policy) != checked["zone_root"]:
        raise ValueError("complete records do not match the signed Zone root")
    return checked


def verify_archive(config, authority, *, authorization, snapshot, records, time_low, time_high, watermarks):
    """Authenticate a maintenance archive and record its observation.

    The caller must use a maintenance-only watermark store, independent of the
    online resolver's store; this function does not coordinate OnlinePolicy.
    """
    checked = check_archive(config, authority, authorization=authorization, snapshot=snapshot, records=records,
                            time_low=time_low, time_high=time_high)
    _admit(watermarks, checked)
    return checked


@dataclass(frozen=True)
class SignedAnswer:
    name: str
    kind: str
    value: str | None
    authority: Authority
    root: str
    scope: str
    sequence: int
    digest: str
    not_before: int
    not_after: int
    ttl: int
    verified_at: float

    @property
    def outcome(self):
        return "record_absent" if self.value is None else "record"


def check_signed_lookup(config, authority, name, kind, *, authorization, snapshot, proof,
                        time_low, time_high, clock=monotonic):
    """Check an exact opening without mutating the resolver's watermark."""
    key = record_key(authority.domain, name, kind)
    checked = _authenticate(authority, authorization, snapshot, time_low=time_low, time_high=time_high,
                            kind=kind)
    answer = _wasm(config, "verify_zone_record", root=checked["zone_root"], key=key, proof=proof)
    value = record_opening_value(answer)
    return SignedAnswer(name, kind, value, authority, checked["zone_root"], checked["scope"],
                        checked["sequence"], checked["snapshot_digest"], checked["not_before"],
                        checked["not_after"], checked["ttl"], clock())


def query_id(authority, name, kind):
    root = authority.context["namespace_root"]
    namespace = f"{authority.chain}/{root['txid']}:{root['vout']}"
    return Query(namespace, authority.rules, name, kind)


class SignedLookupCache:
    """Reuse verified answers without moving their UTC or original TTL deadlines.

    Watermark lookup is an independent observation and is not held across a
    cache operation. A later watermark advance may race the returned answer;
    callers requiring a final online decision need their own admission policy.
    The host clock must not re-enter this cache; attempted reentry fails the
    outer operation even if the callback catches the exception.
    """

    def __init__(self, policy, watermarks, *, clock=monotonic):
        self.watermarks = watermarks
        self._entries = {}
        # Distinct wrappers let a reader detect replacement even if the same
        # SignedAnswer object is invalidated and subsequently reinserted.
        self._lock = RLock()
        self._clock_active = False
        self._clock_violation = False

        def guarded_clock():
            self._clock_active = True
            self._clock_violation = False
            try:
                value = clock()
                # A callback cannot hide a rejected reentrant operation by
                # swallowing the exception; the outer operation fails too.
                if self._clock_violation:
                    raise RuntimeError("cache operations cannot re-enter the cache clock")
                return value
            finally:
                self._clock_active = False

        self.cache = LookupCache(policy, clock=guarded_clock)

    def _check_clock_reentry(self):
        # A host clock must not modify this cache while a timer is being
        # inspected or written: its caller may still act on the old timer.
        if self._clock_active:
            self._clock_violation = True
            raise RuntimeError("cache operations cannot re-enter the cache clock")

    def store(self, answer):
        authority = answer.authority
        key = query_id(authority, answer.name, answer.kind)
        view = View(authority.target, authority.height)
        with self._lock:
            self._check_clock_reentry()
            previous_entry = self._entries.get(key)
            previous = None if previous_entry is None else previous_entry[0]
            if (previous is not None and previous.digest == answer.digest
                    and (previous.authority.target, previous.authority.height) == (view.block, view.height)):
                return
            # If validation or the host clock fails, keep neither half of
            # the old entry; a later verified lookup can populate it again.
            self._entries.pop(key, None)
            self.cache.discard(key)
            self.cache.store_verified(key, view, answer.outcome, answer.value, ttl=answer.ttl, verified_at=answer.verified_at,
                                      expire_at_height=authority.effective_expiry_height,
                                      dependencies=(authority.parent_outpoint, authority.control_outpoint))
            self._entries[key] = (answer,)

    def lookup(self, key, view, *, time_low, time_high, public_read):
        with self._lock:
            self._check_clock_reentry()
            entry = self._entries.get(key)
        if entry is None or type(time_low) not in (int, float) or type(time_high) not in (int, float):
            return None
        answer = entry[0]
        if not answer.not_before <= time_low <= time_high < answer.not_after:
            return None
        # Do not hold the cache lock while acquiring SQLite's locks: a host
        # may need to invalidate the cache while its watermark write is open.
        mark = self.watermarks.lookup(answer.scope)
        if (mark is None or mark.conflicted or (mark.sequence, mark.digest) != (answer.sequence, answer.digest)):
            return None
        with self._lock:
            self._check_clock_reentry()
            if self._entries.get(key) is not entry:
                return None
            result = self.cache.lookup(key, view, in_selected_chain=lambda *_: False, public_read=public_read)
            # Fail closed if the selected cache entry changed while checking.
            if self._entries.get(key) is not entry or result.status != "cached":
                return None
            return answer, signed_cache_ttl(result.remaining_ttl, not_after=answer.not_after, time_upper=time_high)

    def store_online(self, answer, *, started, now, key=None):
        """Store a freshly reverified network result using its policy clock.

        Equal digests may be renewed only after a fresh network verification,
        not by a cache hit. The caller serializes admission and invalidation.
        """
        answer = replace(answer, verified_at=started)
        authority = answer.authority
        if key is None:
            key = query_id(authority, answer.name, answer.kind)
        view = View(authority.target, authority.height)
        with self._lock:
            self._check_clock_reentry()
            self._entries.pop(key, None)
            self.cache.discard(key)
            self.cache.store_verified(key, view, answer.outcome, answer.value, ttl=answer.ttl,
                                      verified_at=started, now=now, expire_at_height=authority.effective_expiry_height,
                                      dependencies=(authority.parent_outpoint, authority.control_outpoint))
            self._entries[key] = (answer,)

    def peek_online(self, key):
        """Obtain an opaque entry for a later guarded online read."""
        with self._lock:
            self._check_clock_reentry()
            return self._entries.get(key)

    def inspect_online(self, key, view, entry, *, mark):
        """Return one exact cache deadline; the owner checks final time later."""
        with self._lock:
            self._check_clock_reentry()
            if entry is None or self._entries.get(key) is not entry:
                return None
            answer = entry[0]
            if (mark is None or mark.conflicted
                    or (mark.sequence, mark.digest) != (answer.sequence, answer.digest)):
                return None
            cached = self.cache.peek(key)
            if (cached is None or cached.view != view or cached.outcome != answer.outcome
                    or cached.value != answer.value or type(cached.expire_at_height) is not int
                    or cached.expire_at_height <= view.height):
                return None
            return answer, cached.fresh_until

    def discard(self, key):
        with self._lock:
            self._check_clock_reentry()
            self._entries.pop(key, None)
            self.cache.discard(key)

    def invalidate_outpoint(self, outpoint):
        with self._lock:
            self._check_clock_reentry()
            self.cache.invalidate_outpoint(outpoint)
            self._entries = {key: entry for key, entry in self._entries.items()
                             if outpoint not in (entry[0].authority.parent_outpoint, entry[0].authority.control_outpoint)}


def verify_historical_record(config, apex, name, kind, policy_bundle, *, target, height, time_low, time_high,
                             signed_packet=None, legacy_bundle=None):
    """Verify a record in an explicitly selected historical view without writes."""
    record_key(apex, name, kind)
    authority = verify_authority(config, apex, policy_bundle, target=target, height=height)
    if authority.policy_value is None:
        if legacy_bundle is None or signed_packet is not None:
            raise ValueError("on-chain historical lookup requires authenticated policy absence")
        value = verify_legacy_record(config, authority, name, kind, legacy_bundle)
        return {"status": "record_absent" if value is None else "record", "value": value,
                "target": target, "height": height, "outpoint": authority.control_outpoint,
                "verification_scope": "historical"}
    answer = _check_historical_packet(config, authority, name, kind, signed_packet,
                                      time_low=time_low, time_high=time_high)
    return _historical_result(answer)


def _check_historical_packet(config, authority, name, kind, signed_packet, *, time_low, time_high):
    """Pure historical opening; signed interval is not evidence of past existence."""
    if type(signed_packet) is not dict or set(signed_packet) != {"authorization", "snapshot", "proof"}:
        raise ValueError("signed record evidence required by the authenticated policy")
    return check_signed_lookup(config, authority, name, kind, **signed_packet, time_low=time_low, time_high=time_high)


def _historical_result(answer):
    return {"status": answer.outcome, "value": answer.value, "target": answer.authority.target,
            "height": answer.authority.height, "outpoint": answer.authority.control_outpoint,
            "snapshot_sequence": answer.sequence, "snapshot_digest": answer.digest, "not_after": answer.not_after,
            "verification_scope": "historical", "snapshot_existence_at_time": "not_proven"}


def _signing_key(path):
    return load_pem_private_key(_read(path, 8192), password=None)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--apex", required=True)
    parser.add_argument("--policy-bundle", required=True, type=Path)
    parser.add_argument("--target", required=True)
    parser.add_argument("--height", required=True, type=int)
    parser.add_argument("--fixed-slot-regtest", action="store_true", help="use a locally approved BEEF regtest view")
    commands = parser.add_subparsers(dest="operation", required=True)
    authorize = commands.add_parser("authorize", help="sign the authenticated policy using the holder key")
    authorize.add_argument("--owner-key", required=True, type=Path)
    authorize.add_argument("--output", required=True, type=Path)
    publish = commands.add_parser("publish", help="sign a new complete Zone snapshot using the agent key")
    publish.add_argument("--agent-key", required=True, type=Path)
    publish.add_argument("--authorization", required=True, type=Path)
    publish.add_argument("--records", required=True, type=Path)
    publish.add_argument("--output", required=True, type=Path)
    sequence = publish.add_mutually_exclusive_group(required=True)
    sequence.add_argument("--signer-db", type=Path, help="use existing durable signer state")
    sequence.add_argument("--sequence", type=int, help="provide a manual sequence for a historical fixture")
    publish.add_argument("--publication-id", help="stable 16-byte lowercase hexadecimal operation ID (required with --signer-db)")
    for flag in ("not-before", "not-after", "ttl"):
        publish.add_argument("--" + flag, required=True, type=int)
    verify = commands.add_parser("verify-historical", help="verify a selected historical record without changing watermarks")
    verify.add_argument("--name", required=True)
    verify.add_argument("--kind", required=True)
    evidence = verify.add_mutually_exclusive_group(required=True)
    evidence.add_argument("--packet", type=Path)
    evidence.add_argument("--legacy-bundle", type=Path)
    incoming = commands.add_parser("import", help="validate and retain a complete signed Zone archive")
    incoming.add_argument("--archive", required=True, type=Path)
    incoming.add_argument("--output", required=True, type=Path)
    prove = commands.add_parser("prove", help="generate a record packet from a verified complete archive")
    prove.add_argument("--archive", required=True, type=Path)
    prove.add_argument("--name", required=True)
    prove.add_argument("--kind", required=True)
    prove.add_argument("--output", required=True, type=Path)
    for command in (publish, verify, incoming, prove):
        command.add_argument("--utc-lower", type=int, required=True, help="locally selected UTC Unix time lower bound")
        command.add_argument("--utc-upper", type=int, required=True, help="locally selected UTC Unix time upper bound")
        if command is not verify:
            command.add_argument("--watermarks", required=True, type=Path)
    args = parser.parse_args()
    if args.operation == "publish" and ((args.signer_db is None) != (args.publication_id is None)):
        parser.error("--publication-id is required with --signer-db and unavailable with --sequence")
    selected = {"target": args.target, "height": args.height}
    if args.fixed_slot_regtest:
        fixed = _decode(_read(args.config, 2 * 1024 * 1024))
        route = _decode(_read(args.policy_bundle, 2 * 1024 * 1024))
        authority = verify_fixed_slot_authority(fixed, args.apex, route, **selected)
        config = SimpleNamespace(manifest=fixed["manifest"], manifest_sha256=fixed["manifest_sha256"])
    else:
        try:
            from bsv_delegated_resolution import load_config
        except ModuleNotFoundError as error:
            if error.name != "bsv_delegated_resolution":
                raise
            parser.error("this reference bundle supports --fixed-slot-regtest")

        config = load_config(args.config)
        bundle = _read(args.policy_bundle, config.max_transport_bytes)
    if args.operation == "verify-historical":
        checks = {"time_low": args.utc_lower, "time_high": args.utc_upper}
        packet = _decode(_read(args.packet, 131072)) if args.packet else None
        if args.fixed_slot_regtest:
            if args.legacy_bundle:
                raise ValueError("legacy record lookup uses the ordinary delegated bundle profile")
            result = _historical_result(_check_historical_packet(config, authority, args.name, args.kind, packet, **checks))
        else:
            legacy = _read(args.legacy_bundle, config.max_transport_bytes) if args.legacy_bundle else None
            result = verify_historical_record(config, args.apex, args.name, args.kind, bundle, **selected, **checks,
                             signed_packet=packet, legacy_bundle=legacy)
        print(_json_bytes(result).decode())
        return
    if not args.fixed_slot_regtest:
        authority = verify_authority(config, args.apex, bundle, **selected)
    if authority.policy_value is None:
        raise ValueError("no signed Zone policy at the selected view")
    if args.operation == "authorize":
        owner_key = _signing_key(args.owner_key)
        if public_key_hash160(compressed_public_key(owner_key)) != authority.owner_hash160:
            raise ValueError("private key does not match the authenticated Lease holder")
        authorization = sign_authorization(authority.policy_value, authority.context, owner_key)
        _save(args.output, _json_bytes(authorization))
        return
    checked_at = {"time_low": args.utc_lower, "time_high": args.utc_upper,
                  "watermarks": SnapshotWatermarks(args.watermarks)}
    if args.operation == "publish":
        authorization = _decode(_read(args.authorization, 4096))
        records = _decode(_read(args.records, MAX_ZONE_BYTES))
        fields = {"not_before": args.not_before, "not_after": args.not_after, "ttl": args.ttl,
                  "agent_key": _signing_key(args.agent_key)}
        if args.signer_db is None:
            snapshot = sign_records(config, args.apex, authority.policy_value, authorization, records,
                                    sequence=args.sequence, **fields)
        else:
            zone_root = _records_root(config, authority.domain, records, parse_policy(authority.policy_value))
            snapshot = SnapshotSigner(args.signer_db).prepare(
                authority.policy_value, authority.context, authority.owner_hash160, authorization,
                publication_id=args.publication_id, zone_root=zone_root,
                time_low=args.utc_lower, time_high=args.utc_upper, **fields,
            )
        archive = {"authorization": authorization, "snapshot": snapshot, "records": records}
    else:
        archive = _decode(_read(args.archive, MAX_ZONE_BYTES + 8192))
    if not isinstance(archive, dict) or set(archive) != {"authorization", "snapshot", "records"}:
        raise ValueError("invalid signed Zone archive")
    checked = verify_archive(config, authority, **archive, **checked_at)
    if args.operation == "prove":
        if args.kind not in parse_policy(authority.policy_value)["record_types"]:
            raise ValueError("record type is outside the authenticated policy")
        output = {"authorization": archive["authorization"], "snapshot": archive["snapshot"],
                  "proof": prove_record(config, args.apex, args.name, args.kind, archive["records"])}
    else:
        output = archive
    _save(args.output, _json_bytes(output))
    print(_json_bytes(checked).decode())


if __name__ == "__main__":
    try:
        main()
    except SignedZoneTimeError as error:
        print(_json_bytes({"status": error.status}).decode(), file=sys.stderr)
        raise SystemExit(2)
    except SnapshotSequenceError as error:
        print(_json_bytes({"status": error.status, "detail": str(error)}).decode(), file=sys.stderr)
        raise SystemExit(2)
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(2)
