#!/usr/bin/env python3
"""Run one operator's durable MessageBox and Overlay recovery."""

from argparse import ArgumentParser
from base64 import b64decode, b64encode
import os
from pathlib import Path
import re
import sqlite3
import ssl
from time import monotonic, sleep
from types import SimpleNamespace
from urllib.parse import urlsplit

from bsv_overlay_peer_recovery import PeerOverlayRecovery
from bsv_peer_archive import fetch_event
from bsv_peer_event_inbox import MAX_DIRECT_FRAME_BYTES
from bsv_peer_mailbox import MAX_MAILBOX_BODY, MAX_MAILBOX_PAGE, PeerMailbox
from bsv_signed_overlay_client import ERRORS, operator_overlay_lookup
from bsv_zone_io import decode, json_bytes, read_bounded, save_atomic


_SETTINGS = {"provider", "stage", "approval", "database", "archive",
             "route_sources", "identity", "peers", "mailbox"}
_IDENTITY = re.compile(r"(?:02|03)[0-9a-f]{64}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_RETRYABLE = (*ERRORS, sqlite3.Error)


def _identity(value):
    if type(value) is not str or _IDENTITY.fullmatch(value) is None:
        raise ValueError("expected a compressed MessageBox public identity")
    return value


def _mailbox_id(value):
    if type(value) is not str or not 0 < len(value) <= 128 or not value.isascii() or not value.isprintable():
        raise ValueError("invalid mailbox delivery ID")
    return value


def _body(value):
    if type(value) is not str or not 0 < len(value) <= 4 * ((MAX_MAILBOX_BODY + 2) // 3):
        raise ValueError("mailbox body exceeds its byte bound")
    raw = b64decode(value, validate=True)
    if not 0 < len(raw) <= MAX_MAILBOX_BODY or b64encode(raw).decode("ascii") != value:
        raise ValueError("expected canonical mailbox body bytes")
    return raw


def _archive_source(value, directory):
    ca = None
    if type(value) is str:
        endpoint, scheme = value, "http"
    elif type(value) is dict and value.keys() == {"endpoint", "tls_ca"}:
        endpoint, scheme = value["endpoint"], "https"
        ca = (directory / value["tls_ca"]).resolve(strict=True)
        ssl.create_default_context(cafile=ca)
    else:
        raise ValueError("configure the peer archive endpoint and, for HTTPS, its CA")
    if type(endpoint) is not str or any(ord(char) < 33 for char in endpoint):
        raise ValueError("invalid approved peer archive endpoint")
    address = urlsplit(endpoint)
    if (address.scheme != scheme or not address.hostname or address.port == 0
            or address.username is not None or address.password is not None or address.query or address.fragment
            or (scheme == "http" and address.hostname != "127.0.0.1")):
        raise ValueError("invalid approved peer archive endpoint")
    return address.geturl().rstrip("/"), ca


class EventArchive:
    """Publish immutable event files and fetch peer bytes from approved origins."""

    def __init__(self, path, peers, directory):
        self.path = path
        self.path.mkdir(mode=0o700, exist_ok=True)
        self.sources = {peer: _archive_source(origin, directory) for peer, origin in peers.items()}

    def publish(self, digest, frame):
        path = self.path / digest
        if path.exists():
            if read_bounded(path, len(frame)) != frame:
                raise ValueError("the archived event differs from its verified outbox bytes")
        else:
            save_atomic(path, frame)

    def fetch(self, sender, digest, size):
        if _DIGEST.fullmatch(digest) is None or not 0 < size <= MAX_DIRECT_FRAME_BYTES:
            raise ValueError("invalid archive request identity or length")
        endpoint, ca = self.sources[sender]
        return fetch_event(f"{endpoint}/{digest}", ca, size)


class PeerOperator:
    """Schedule mailbox delivery, recovery, and queued notification retries."""

    def __init__(self, recovery, mailbox, archive):
        self.recovery, self.mailbox, self.archive = recovery, mailbox, archive
        self.mailbox_cursor = None
        self.outbox_cursor = None
        self.receipts = []
        self.mailbox_failed = False

    def _send(self, recipient, body):
        if self.mailbox_failed:
            raise OSError("mailbox unavailable in this pass")
        try:
            reply = self.mailbox.request("send", recipient=recipient, body=b64encode(body).decode("ascii"))
        except OSError:
            self.mailbox_failed = True
            raise
        encrypted = reply.get("encrypted_bytes")
        if encrypted is not None and (type(encrypted) is not int or not 0 < encrypted <= 16 * 1024):
            raise ValueError("invalid mailbox send byte count")
        return {"recipient": recipient, "mailbox_id": _mailbox_id(reply["mailbox_id"]),
                "body_bytes": len(body), "encrypted_bytes": encrypted}

    def _reply(self, recipient, body):
        self.receipts.append(self._send(recipient, body))

    def _receive(self):
        result = {"received": []}
        try:
            page = self.mailbox.request("list", cursor=self.mailbox_cursor)
            items, cursor = page["messages"], page["cursor"]
            if (type(items) is not list or len(items) > MAX_MAILBOX_PAGE
                    or (cursor is not None and (type(cursor) is not str or not 0 < len(cursor) <= 128
                                                or cursor == self.mailbox_cursor))):
                raise ValueError("invalid mailbox page")
        except _RETRYABLE as error:
            self.mailbox_cursor = None
            self.mailbox_failed = True
            return {**result, "error": str(error)[:256]}
        attempted_ack = False
        for item in items:
            try:
                sender, mailbox_id = _identity(item["sender"]), _mailbox_id(item["mailbox_id"])
                body = _body(item["body"])
                encrypted = item["encrypted_bytes"]
                if type(encrypted) is not int or not 0 < encrypted <= 16 * 1024:
                    raise ValueError("invalid mailbox receive byte count")

                def acknowledge():
                    nonlocal attempted_ack
                    attempted_ack = True
                    try:
                        self.mailbox.request("ack", mailbox_id=mailbox_id)
                    except OSError:
                        self.mailbox_failed = True
                        raise

                admitted = self.recovery.receive_message(body, authenticated_sender=sender, acknowledge=acknowledge)
                result["received"].append({**admitted, "body_bytes": len(body), "encrypted_bytes": encrypted})
            except _RETRYABLE as error:
                result["received"].append({"status": "retained", "reason": str(error)[:256]})
                if self.mailbox_failed:
                    break
        # The SDK paginates by offset. Even an uncertain ACK may delete a
        # row and shift later deliveries, so restart from the head after ACK.
        self.mailbox_cursor = None if attempted_ack else cursor
        return result

    def _outgoing(self):
        sent = []
        inbox = self.recovery.approved_inbox()
        pending = inbox.pending_outgoing(MAX_MAILBOX_PAGE, after=self.outbox_cursor)
        self.outbox_cursor = ((pending[-1]["recipient"], pending[-1]["message_id"])
                              if len(pending) == MAX_MAILBOX_PAGE else None)
        for row in pending:
            recipient, digest = row["recipient"], row["message_id"]
            try:
                material = inbox.outgoing(recipient, digest)
                if material is None:
                    continue
                notice, frame = material
                self.archive.publish(digest, frame)
                sent.append({**self._send(recipient, notice), "message_id": digest})
            except _RETRYABLE as error:
                sent.append({**row, "status": "pending", "reason": str(error)[:256]})
                if self.mailbox_failed:
                    self.outbox_cursor = None
                    break
        return sent

    def tick(self, *, poll_routes, resend):
        self.receipts = []
        self.mailbox_failed = False
        mailbox = self._receive()
        try:
            result = self.recovery.run(fetch=self.archive.fetch, reply=self._reply, poll_routes=poll_routes)
        except _RETRYABLE as error:
            result = {"notifications": [], "recovery": {"status": "recovery_unavailable", "reason": str(error)[:256]}}
        sent = []
        if resend and not self.mailbox_failed:
            try:
                sent = self._outgoing()
            except _RETRYABLE as error:
                sent = [{"status": "pending", "reason": str(error)[:256]}]
        return {"status": "tick", "mailbox": mailbox, "sent": sent, "receipts": self.receipts, **result}


def _operator(path):
    settings = decode(read_bounded(path, 32 * 1024))
    if type(settings) is not dict or settings.keys() != _SETTINGS or type(settings["peers"]) is not dict:
        raise ValueError("expected one operator configuration with configured mailbox peers and local paths")
    directory = path.parent
    local_fields = _SETTINGS - {"identity", "peers", "mailbox"}
    if any(type(settings[key]) is not str or not settings[key] for key in local_fields):
        raise ValueError("expected operator-owned file paths")
    paths = {key: (directory / settings[key]).resolve() for key in local_fields}
    if len({path, *paths.values()}) != len(paths) + 1:
        raise ValueError("operator settings, paths, and data stores must be distinct")
    identity = _identity(settings["identity"])
    peers = tuple(map(_identity, settings["peers"]))
    if identity in peers or not peers:
        raise ValueError("configure remote mailbox identities for this operator")
    sources = decode(read_bounded(paths["route_sources"], 16 * 1024))
    send = operator_overlay_lookup(sources, directory=paths["route_sources"].parent)
    wasm = SimpleNamespace(manifest=Path(os.environ["YNS_DIRECT_ZONE_MANIFEST"]).resolve(strict=True),
                           manifest_sha256=os.environ["YNS_DIRECT_ZONE_MANIFEST_SHA256"])
    recovery = PeerOverlayRecovery(paths["provider"], paths["stage"], paths["approval"], paths["database"],
                                   wasm, identity=identity, peers=peers, checkout=os.environ["YNS_DIRECT_FOURTHGRAPH"],
                                   send=send, origins=sources)
    mailbox = PeerMailbox(settings["mailbox"], identity)
    return PeerOperator(recovery, mailbox, EventArchive(paths["archive"], settings["peers"], directory))


def _print(result):
    print(json_bytes(result).decode("ascii"), flush=True)


def _serve(operator, args):
    _print({"status": "ready", "identity": operator.recovery.identity})
    next_poll = next_send = 0.0
    previous = None
    while True:
        started = monotonic()
        poll, resend = started >= next_poll, started >= next_send
        result = operator.tick(poll_routes=poll, resend=resend)
        if result != previous:
            _print(result)
            previous = result
        if args.once:
            return
        finished = monotonic()
        if poll:
            next_poll = finished + args.poll_interval
        if resend:
            next_send = finished + args.resend_interval
        sleep(max(0, args.interval - (finished - started)))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--interval", type=float, default=1)
    serve.add_argument("--poll-interval", type=float, default=5)
    serve.add_argument("--resend-interval", type=float, default=30)
    serve.add_argument("--once", action="store_true", help="run one bounded pass and exit")
    queue = commands.add_parser("queue")
    queue.add_argument("event", type=Path, help="locally obtained confirmed event JSON")
    queue.add_argument("--recipient", action="append", help="configured peer identity, defaults to all peers")
    args = parser.parse_args()
    if args.command == "serve" and (not 0.25 <= args.interval <= 600
                                    or not 0.25 <= args.poll_interval <= 3600
                                    or not 0.25 <= args.resend_interval <= 3600):
        parser.error("mailbox interval must be 0.25–600 seconds and poll/retry intervals 0.25–3600 seconds")
    try:
        operator = _operator(args.config.resolve(strict=True))
        if args.command == "queue":
            event = decode(read_bounded(args.event, MAX_DIRECT_FRAME_BYTES))
            inbox = operator.recovery.approved_inbox()
            recipients = list(dict.fromkeys(args.recipient or sorted(inbox.peers)))
            if any(recipient not in inbox.peers for recipient in recipients):
                raise ValueError("event recipients must be configured mailbox peers")
            for recipient in recipients:
                inbox.queue(event, recipient)
            _print({"status": "queued", "recipients": recipients})
        else:
            try:
                _serve(operator, args)
            finally:
                operator.mailbox.close()
    except KeyboardInterrupt:
        return
    except _RETRYABLE as error:
        parser.exit(2, f"peer operator failed: {error}\n")


if __name__ == "__main__":
    main()
