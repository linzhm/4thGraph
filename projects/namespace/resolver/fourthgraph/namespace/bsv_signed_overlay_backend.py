#!/usr/bin/env python3
"""Local signed Zone backend for an OverlayExpress host.

Run `python bsv_signed_overlay_backend.py CONFIG OPERATION` with one JSON
object on stdin. The local import command is separate from public lookup.
"""

from argparse import ArgumentParser
import base64
import binascii
import json
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

from bsv_direct_lookup import DIRECT_PROFILE, direct_query, direct_signed_authority, direct_verify, local_delegation_provenance
from bsv_offchain_authority import verify_fixed_slot_authority
from bsv_offchain_resolution import check_archive, prove_record, record_key
from bsv_signed_zone_discovery import NSCache
from bsv_signed_zone_store import ArchiveRef, MAX_ARCHIVE_BYTES, SignedZoneStore, VerifiedArchive
from bsv_zone_io import DNS_KINDS, dns_relative_name
from bsv_zone_io import decode as _decode, json_bytes as _json_bytes, read_bounded as _read, wasm_state as _wasm
from yns_offchain_wire import SignedZoneTimeError, parse_policy, validate_time_interval, verify_signed_zone


MAX_CONFIG_BYTES = 4 * 1024 * 1024
MAX_REQUEST_BYTES = 4 * ((MAX_ARCHIVE_BYTES + 2) // 3) + 8192
MAX_LOOKUP_REQUEST_BYTES = 4096
MAX_OVERLAY_ARCHIVE_BYTES = 700 * 1024  # Base64 must fit one 1 MiB lookup context.
OPERATIONS = ("authority", "import", "route", "inventory", "archive", "record", "dns_record")


def _fields(value, required=(), optional=()):
    if type(value) is not dict or not set(required) <= value.keys() <= set(required) | set(optional):
        raise ValueError("unexpected signed Zone backend fields")
    return value


def _archive(raw):
    return _fields(_decode(raw), ("authorization", "snapshot", "records"))


def _archive_bytes(value):
    if type(value) is dict:
        return _json_bytes(value)
    if type(value) is not str:
        raise ValueError("expected a signed archive object or base64 bytes")
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError("invalid archive base64") from error
    if base64.b64encode(raw).decode("ascii") != value:
        raise ValueError("archive base64 is not canonical")
    return raw


def _reference_json(reference):
    return None if reference is None else json.loads(reference.encode())


def _read_reference(value):
    if type(value) is not dict:
        raise ValueError("expected an archive reference object")
    return ArchiveRef.decode(json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("ascii"))


class SignedOverlayBackend:
    """Serve only the authority and signed archive bound to the local view."""

    def __init__(self, config, directory):
        direct = type(config) is dict and "profile" in config
        if direct:
            _fields(config, ("profile", "domain", "view", "root_outpoint", "chain", "rules",
                             "name", "kind", "payload", "zone_store"))
            store = _fields(config["zone_store"], ("fourthgraph", "manifest", "manifest_sha256",
                                                   "store", "time_low", "time_high"), ("max_archive_bytes",))
        else:
            store = _fields(config, ("chain_config", "route", "index_proof", "store", "time_low", "time_high"),
                            ("domain", "max_archive_bytes", "replica_origin", "zone_records", "dns_rrsets"))
        validate_time_interval(store["time_low"], store["time_high"])
        self.time = {"time_low": store["time_low"], "time_high": store["time_high"]}
        self.store_path = directory / store["store"]
        if direct:
            self.store_path = self.store_path.resolve()
        self.max_archive_bytes = store.get("max_archive_bytes", MAX_OVERLAY_ARCHIVE_BYTES)
        if type(self.max_archive_bytes) is not int or not 0 < self.max_archive_bytes <= MAX_OVERLAY_ARCHIVE_BYTES:
            raise ValueError("archive limit exceeds the bounded BRC-24 context profile")

        self._direct_question = None
        if direct:
            self._select_direct(config, store, directory)
            return

        chain_config = dict(config["chain_config"])
        for name in ("fourthgraph", "manifest"):
            chain_config[name] = str(directory / chain_config[name])
        self.view = chain_config["view"]
        self.route = config["route"]
        self.index_proof = config["index_proof"]
        self.wasm = SimpleNamespace(manifest=Path(chain_config["manifest"]), manifest_sha256=chain_config["manifest_sha256"])
        self.domain = config.get("domain", "pay.mo")
        self.authority = verify_fixed_slot_authority(chain_config, self.domain, self.route,
                                                     target=self.view["target"], height=self.view["height"])
        self.zone_records = config.get("zone_records")
        self.dns_rrsets = config.get("dns_rrsets")
        if "dns_rrsets" in config and (type(self.dns_rrsets) is not list or type(self.zone_records) is not list):
            raise ValueError("DNS/1 provisioning requires both outer Zone records and RRsets")

    def _select_direct(self, config, store, directory):
        name, kind = config["name"], config["kind"]
        root, _ = direct_query(name, kind)
        labels = name.split(".")
        if config["profile"] != DIRECT_PROFILE or root != config["domain"] or len(labels) < 2:
            raise ValueError("expected a delegated direct signed Zone for the configured root label")
        chain_config = {field: config[field] for field in ("profile", "chain", "rules", "root_outpoint", "view")}
        chain_config["fourthgraph"] = str(directory / store["fourthgraph"])
        self.view = chain_config["view"]
        self.wasm = SimpleNamespace(manifest=directory / store["manifest"], manifest_sha256=store["manifest_sha256"])
        payload = config["payload"]
        pins = local_delegation_provenance(payload)
        head = direct_signed_authority(direct_verify(self.wasm, chain_config, name, kind, payload,
                                                     compact_provenance=pins))
        apex = ".".join(labels[-2:])
        if ((head.domain, head.chain, head.rules) != (apex, chain_config["chain"], chain_config["rules"])
                or (head.target, head.height) != (self.view["target"], self.view["height"])
                or head.context["namespace_root"] != chain_config["root_outpoint"]
                or head.context["outpoint"] != payload["delegation"]["child"]["lease_outpoint"]):
            raise ValueError("direct signed authority differs from the approved delegated Zone and Lease")
        self.domain, self.authority = head.domain, head
        self._direct_question = (name, kind)

    def archive_store(self):
        """Open the archive and notice store for this locally approved backend."""
        return SignedZoneStore(self.store_path, max_archive_bytes=self.max_archive_bytes)

    def _result(self, checked):
        head = self.authority
        return VerifiedArchive(scope=checked["scope"], sequence=checked["sequence"],
                               snapshot_digest=checked["snapshot_digest"], domain=self.domain,
                               target=head.target, height=head.height)

    def _verify_new(self, raw):
        return self._result(check_archive(self.wasm, self.authority, **_archive(raw), **self.time))

    def _current(self, *, digest=None, size=None):
        if not self.store_path.is_file() or self.authority.policy_value is None:
            return None
        store = self.archive_store()
        head = self.authority
        reference = store.discover(self.domain, head.target, head.height)
        if reference is None or (digest is not None and digest != reference.object_digest
                                 or size is not None and size != reference.size):
            return None
        raw = store.fetch(reference.object_digest, reference.size)
        if raw is None:
            raise ValueError("selected archive is unavailable by its stored digest and size")
        archive = _archive(raw)
        kind = parse_policy(head.policy_value)["record_types"][0]
        # A full Zone replay is needed at import, after which exact retained
        # bytes can be matched by digest. Recheck authority and time on reads.
        try:
            checked = verify_signed_zone(head.policy_value, head.context, head.owner_hash160,
                                         archive["authorization"], archive["snapshot"], kind=kind, **self.time)
        except SignedZoneTimeError:
            return None
        actual = self._result(checked)
        if (actual.scope, actual.sequence, actual.snapshot_digest) != (reference.scope, reference.sequence,
                                                                       reference.snapshot_digest):
            raise ValueError("stored reference does not match the signed snapshot")
        return reference, raw, archive, checked

    def run(self, operation, request):
        required = {"import": ("archive",), "archive": ("digest", "size"),
                    "record": ("name", "kind"), "dns_record": ("name", "kind")}.get(operation, ())
        optional = {"import": ("reference", "baseline", "notice"), "record": ("digest",)}.get(operation, ())
        _fields(request, required, (*optional, "target", "height"))
        head = self.authority
        if "target" in request or "height" in request:
            if type(request.get("height")) is not int or (request.get("target"), request["height"]) != (head.target, head.height):
                raise ValueError("requested view differs from the locally selected view")

        if operation == "authority":
            store_path = str(self.store_path.resolve())
            identity = [self.domain, head.chain, head.context["namespace_root"], head.rules,
                        self.wasm.manifest_sha256, store_path]
            result = {"domain": self.domain, "target": head.target, "height": head.height,
                      "outpoint": head.context["outpoint"], "view": self.view, "identity": identity}
            if self._direct_question is None:
                NSCache(ttl=0).verify_and_store(self.wasm, head, self.index_proof)
            else:
                identity.insert(0, DIRECT_PROFILE)
                result["store_path"] = store_path
            return result
        if operation in ("route", "dns_record") and self._direct_question is not None:
            raise ValueError("managed direct Zone backend only serves archive and signed record operations")
        if operation == "route":
            NSCache(ttl=0).verify_and_store(self.wasm, head, self.index_proof)
            return {"route": self.route, "index_proof": self.index_proof}
        if operation == "dns_record":
            relative = dns_relative_name(self.domain, request["name"], request["kind"])
            if self.dns_rrsets is None or head.policy_value is not None or request["kind"] not in DNS_KINDS:
                return {"status": "evidence_unavailable"}
            if _wasm(self.wasm, "zone_root", records=self.zone_records)["zone"] != head.zone_root:
                raise ValueError("DNS/1 provisioning does not match the authenticated Zone")
            proof = _wasm(self.wasm, "prove_dns_zone", records=self.zone_records, rrsets=self.dns_rrsets,
                          relative=relative, kind=request["kind"])
            return {"status": "ready", "proof": proof}
        if operation == "import":
            reference = _read_reference(request["reference"]) if "reference" in request else None
            baseline = _read_reference(request["baseline"]) if "baseline" in request else None
            notice = None
            if "notice" in request:
                key = _fields(request["notice"], ("origin", "notice_id"))
                notice = (key["origin"], key["notice_id"])
            raw = _archive_bytes(request["archive"])
            result = self.archive_store().publish(raw, self._verify_new, reference=reference,
                                                  baseline=baseline, notice=notice)
            return {"status": result.status, "reference": _reference_json(result.reference)}
        if operation not in ("inventory", "archive", "record"):
            raise ValueError("unknown signed Zone backend operation")

        digest, size = request.get("digest"), request.get("size")
        if "digest" in request:
            if type(digest) is not str or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ValueError("invalid requested archive digest")
        if operation == "archive" and (type(size) is not int or not 0 < size <= self.max_archive_bytes):
            raise ValueError("invalid requested archive size")
        if operation == "record":
            if self._direct_question is not None and (request["name"], request["kind"]) != self._direct_question:
                raise ValueError("record request differs from the approved direct query")
            key = record_key(self.domain, request["name"], request["kind"])
            if head.policy_value is None:
                if self.zone_records is None or digest is not None:
                    return {"status": "evidence_unavailable"}
                proof = prove_record(self.wasm, self.domain, request["name"], request["kind"], self.zone_records)
                _wasm(self.wasm, "verify_zone_record", root=head.zone_root, key=key, proof=proof)
                return {"status": "ready", "proof": proof}
            if key["kind"] not in parse_policy(head.policy_value)["record_types"]:
                raise ValueError("record type is outside the authenticated policy")

        selected = self._current(digest=digest, size=size)
        if selected is None:
            return {"status": "evidence_unavailable"}
        reference, raw, archive, checked = selected
        if operation == "inventory":
            return {"status": "ready", "reference": _reference_json(reference)}
        if operation == "archive":
            return {"status": "ready", "archive": base64.b64encode(raw).decode("ascii")}

        proof = prove_record(self.wasm, self.domain, request["name"], request["kind"], archive["records"])
        _wasm(self.wasm, "verify_zone_record", root=checked["zone_root"], key=key, proof=proof)
        packet = {"authorization": archive["authorization"], "snapshot": archive["snapshot"], "proof": proof}
        return {"status": "ready", "reference": _reference_json(reference), "packet": packet}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("operation", choices=OPERATIONS)
    parser.add_argument("--framed-config", action="store_true",
                        help="read a four-byte big-endian length and local config from stdin before the request")
    parser.add_argument("--expected-store", type=Path, help="resolved store path selected when the direct host activated")
    args = parser.parse_args()
    if args.framed_config:
        # The host supplies the resolved path used when it read these bytes.
        directory = args.config.absolute().parent
        prefix = sys.stdin.buffer.read(4)
        size = int.from_bytes(prefix, "big")
        if len(prefix) != 4 or not 0 < size <= MAX_CONFIG_BYTES:
            raise ValueError("invalid local Zone configuration frame")
        config = sys.stdin.buffer.read(size)
        if len(config) != size:
            raise ValueError("incomplete local Zone configuration frame")
    else:
        config_path = args.config.resolve(strict=True)
        directory = config_path.parent
        config = _read(config_path, MAX_CONFIG_BYTES)
    limit = MAX_REQUEST_BYTES if args.operation == "import" else MAX_LOOKUP_REQUEST_BYTES
    raw = sys.stdin.buffer.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("signed Zone backend request exceeds its byte limit")
    request = _decode(raw) if raw else {}
    backend = SignedOverlayBackend(_decode(config), directory)
    if args.expected_store is not None and backend.store_path != args.expected_store:
        raise ValueError("signed Zone store path changed after view activation")
    print(_json_bytes(backend.run(args.operation, request)).decode("ascii"))


if __name__ == "__main__":
    try:
        main()
    except (OSError, TypeError, KeyError, ValueError, sqlite3.Error) as error:
        print(_json_bytes({"status": "rejected", "reason": str(error)[:512]}).decode("ascii"), file=sys.stderr)
        raise SystemExit(2)
