#!/usr/bin/env python3
"""Stage authenticated archive hints and fetch exact evidence from configured peers."""

from argparse import ArgumentParser
from pathlib import Path
import re
import sys

from bsv_archive_notice import ArchiveNotice, MAX_MESSAGE_BYTES, carrier_message, open_carrier_message
from bsv_signed_overlay_backend import MAX_CONFIG_BYTES, SignedOverlayBackend
from bsv_signed_overlay_client import _call, _ref, loopback_lookup
from bsv_signed_zone_discovery import configured_origins
from bsv_zone_io import WasmSession, decode, json_bytes, read_bounded


def _wasm(local):
    return WasmSession(local.wasm.manifest, local.wasm.manifest_sha256)


def pack_current_notice(local):
    """Build a hint for the locally selectable archive, if one is available."""
    inventory = local.run("inventory", {})
    if inventory["status"] != "ready":
        raise ValueError("no signed archive is available in the approved view")
    reference = _ref(inventory["reference"], local.authority)
    with _wasm(local) as wasm:
        return carrier_message(wasm, ArchiveNotice(reference, local.authority.control_outpoint))


class ArchiveNoticeInbox:
    """Accept hints from an authenticated host and verify archives before applying them."""

    def __init__(self, local, sources):
        self.local = local
        self.sources = dict(sources)
        if any(type(sender) is not str or not re.fullmatch(r"(?:02|03)[0-9a-f]{64}", sender)
               for sender in self.sources):
            raise ValueError("notice sources require canonical MessageBox identities")
        self.origins = configured_origins(self.sources.values())

    def _check_anchor(self, notice):
        head = self.local.authority
        reference = notice.reference
        if (head.policy_value is None or reference.size > self.local.max_archive_bytes
                or (reference.domain, reference.target, reference.height, notice.lease_outpoint)
                != (head.domain, head.target, head.height, head.control_outpoint)):
            raise ValueError("archive notice differs from the locally approved view or Lease")

    def stage(self, raw, *, authenticated_sender):
        """Return a transport-ACK prerequisite after the notice is durable."""
        origin = self.sources.get(authenticated_sender)
        if origin is None:
            raise ValueError("unconfigured authenticated archive notice sender")
        with _wasm(self.local) as wasm:
            notice = open_carrier_message(wasm, raw)
        self._check_anchor(notice)
        return self.local.archive_store().stage_notice(origin, notice.encode(), notice.reference)

    def pending(self, limit=32, *, after=None):
        """Return resumable work for the local view."""
        head = self.local.authority
        return self.local.archive_store().pending_notices(head.target, head.height, limit, after=after)

    def apply(self, origin, notice_id, send):
        """Fetch exactly the staged object, or recover its durable application receipt."""
        if origin not in self.origins:
            raise ValueError("unconfigured archive notice origin")
        store = self.local.archive_store()
        row = store.read_notice(origin, notice_id)
        if row is None:
            raise ValueError("archive notice has not been staged")
        payload, reference, applied = row
        notice = ArchiveNotice.decode(payload)
        self._check_anchor(notice)
        if notice.reference != reference:
            raise ValueError("staged notice does not identify the stored archive reference")

        key = {"origin": origin, "notice_id": notice_id}
        ref_fields = decode(reference.encode())
        if not applied:
            request = {"digest": reference.object_digest, "size": reference.size}
            archive, _ = _call(send, origin, self.local.authority, "archive", **request)
            if type(archive) is not dict or archive.get("status") != "ready" or "archive" not in archive:
                raise ValueError("peer does not have the exact advertised archive")
            result = self.local.run("import", {"archive": archive["archive"], "reference": ref_fields, "notice": key})
            _, _, applied = store.read_notice(origin, notice_id)
            if not applied:
                status = "different_archive" if result["status"] == "duplicate" else result["status"]
                return {"status": status, **key}
        return {"status": "applied", **key, "reference": ref_fields}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="locally approved signed Zone backend configuration")
    parser.add_argument("--source", action="append", default=[], metavar="IDENTITY=HTTPS_ORIGIN")
    operations = parser.add_subparsers(dest="operation", required=True)
    operations.add_parser("pack", help="write MessageBox plaintext to stdout")
    stage = operations.add_parser("stage", help="read decrypted, authenticated MessageBox plaintext from stdin")
    stage.add_argument("authenticated_sender")
    pending = operations.add_parser("pending", help="list work for the current approved view")
    pending.add_argument("--limit", default=32, type=int)
    pending.add_argument("--after", nargs=2, metavar=("ORIGIN", "NOTICE_ID"), help="last key from the preceding page")
    apply = operations.add_parser("apply", help="apply a staged hint using a configured local SDK endpoint")
    apply.add_argument("origin")
    apply.add_argument("notice_id")
    apply.add_argument("local_endpoint", help="loopback Overlay endpoint selected by the host")
    args = parser.parse_args()

    config = args.config.resolve(strict=True)
    local = SignedOverlayBackend(decode(read_bounded(config, MAX_CONFIG_BYTES)), config.parent)
    if args.operation == "pack":
        sys.stdout.buffer.write(pack_current_notice(local))
        return

    keys = [source.split("=", 1) for source in args.source]
    if any(len(pair) != 2 for pair in keys) or len(dict(keys)) != len(keys):
        parser.error("configure each source identity once as IDENTITY=HTTPS_ORIGIN")
    inbox = ArchiveNoticeInbox(local, dict(keys))
    if args.operation == "stage":
        raw = sys.stdin.buffer.read(MAX_MESSAGE_BYTES + 1)
        result = inbox.stage(raw, authenticated_sender=args.authenticated_sender)
    elif args.operation == "pending":
        result = inbox.pending(args.limit, after=args.after)
    else:
        def send(_origin, question):
            return loopback_lookup(args.local_endpoint, question)

        result = inbox.apply(args.origin, args.notice_id, send)
    print(json_bytes(result).decode("ascii"))


if __name__ == "__main__":
    main()
