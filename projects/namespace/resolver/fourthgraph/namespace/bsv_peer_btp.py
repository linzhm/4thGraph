"""Canonical YNS event references, event bodies and durable receipt frames."""

import json
import re

from bsv_btp_message import open_message, pack_message
from bsv_zone_io import decode
from yns_gossip import MAX_TRANSACTION_BYTES


FRAME = "yns-peer/1"
MESSAGE_SCHEMA = "yns.peer-btp-message/1"
MAX_FRAME_BYTES = 2 * MAX_TRANSACTION_BYTES + 65_536
MAX_REFERENCE_BYTES = 2048
_BTP_KINDS = ("event-ref", "admitted")
_HASH = re.compile(r"[0-9a-f]{64}")
_HEX = re.compile(r"[0-9a-f]+")


def _fields(value, names):
    if type(value) is not dict or value.keys() != set(names):
        raise ValueError("unexpected YNS peer fields")


def _text(value):
    if (type(value) is not str or not 0 < len(value) <= 128
            or not value.isascii() or not value.isprintable() or value.strip() != value):
        raise ValueError("invalid YNS peer scope or endpoint")


def _hash(value):
    if type(value) is not str or _HASH.fullmatch(value) is None:
        raise ValueError("expected a canonical peer digest or Bitcoin display hash")


def _integer(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("YNS peer integer outside its bounds")


def _check_event_body(body):
    _fields(body, ("transaction_hex", "block_hash", "position", "siblings"))
    tx = body["transaction_hex"]
    if (type(tx) is not str or not 0 < len(tx) <= 2 * MAX_TRANSACTION_BYTES
            or len(tx) % 2 or _HEX.fullmatch(tx) is None):
        raise ValueError("expected a bounded canonical peer transaction")
    _hash(body["block_hash"])
    _integer(body["position"], 0, 2**32 - 1)
    siblings = body["siblings"]
    if type(siblings) is not list or len(siblings) > 32:
        raise ValueError("invalid peer inclusion path length")
    for sibling in siblings:
        _hash(sibling)


def _check_frame(frame, kind):
    _fields(frame, ("schema", "scope", "kind", "sender", "recipient", "body"))
    if (frame["schema"] != FRAME or frame["kind"] not in ("event", *_BTP_KINDS)
            or (kind is not None and frame["kind"] != kind)):
        raise ValueError("unexpected YNS peer schema or kind")
    _fields(frame["scope"], ("network", "namespace", "rules", "topic"))
    for value in (*frame["scope"].values(), frame["sender"], frame["recipient"]):
        _text(value)

    body = frame["body"]
    if frame["kind"] == "event":
        _check_event_body(body)
        return

    if frame["kind"] == "event-ref":
        _fields(body, ("message_id", "payload_bytes", "event"))
        _integer(body["payload_bytes"], 1, MAX_FRAME_BYTES)
    else:
        _fields(body, ("message_id", "event"))
    _hash(body["message_id"])
    _fields(body["event"], ("txid", "block_hash"))
    _hash(body["event"]["txid"])
    _hash(body["event"]["block_hash"])


def _canonical(frame):
    return json.dumps(frame, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def encode_frame(scope, kind, sender, recipient, body):
    """Encode a checked frame using the existing compact, sorted peer wire."""
    frame = {"schema": FRAME, "scope": scope, "kind": kind, "sender": sender, "recipient": recipient, "body": body}
    _check_frame(frame, kind)
    raw = _canonical(frame)
    limit = MAX_FRAME_BYTES if kind == "event" else MAX_REFERENCE_BYTES
    if len(raw) > limit:
        raise ValueError("YNS peer frame exceeds its byte limit")
    return raw


def decode_frame(raw, kind=None):
    """Validate framing only. The receiver still checks scope and inclusion locally."""
    limit = MAX_REFERENCE_BYTES if kind in _BTP_KINDS else MAX_FRAME_BYTES
    if type(raw) is not bytes or not 0 < len(raw) <= limit:
        raise ValueError("invalid YNS peer frame length")
    frame = decode(raw)
    _check_frame(frame, kind)
    if ((frame["kind"] in _BTP_KINDS and len(raw) > MAX_REFERENCE_BYTES)
            or raw != _canonical(frame)):
        raise ValueError("expected an exact canonical YNS peer frame")
    return frame


def _check_btp_frame(raw):
    if (type(raw) is not bytes or not 0 < len(raw) <= MAX_REFERENCE_BYTES
            or decode_frame(raw)["kind"] not in _BTP_KINDS):
        raise ValueError("BTP carries peer references and receipts only")


def pack_peer_message(wasm, raw):
    """Carry a small reference or receipt in authenticated transport plaintext."""
    _check_btp_frame(raw)
    return pack_message(wasm, MESSAGE_SCHEMA, raw, max_payload_bytes=MAX_REFERENCE_BYTES)


def open_peer_message(wasm, message):
    """Return exact peer frame bytes for the receiver to process."""
    raw = open_message(wasm, MESSAGE_SCHEMA, message, max_payload_bytes=MAX_REFERENCE_BYTES)
    _check_btp_frame(raw)
    return raw
