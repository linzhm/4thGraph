"""Durable YNS chain observations carried by authenticated MessageBox peers."""

from contextlib import closing
from hashlib import sha256
import json
import os
import re
import sqlite3

from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES
from bsv_peer_btp import decode_frame, encode_frame, open_peer_message, pack_peer_message
from bsv_zone_io import LABEL, WasmSession
from yns_gossip import DEFAULT_TRANSACTION_BYTES


_HASH = re.compile(r"[0-9a-f]{64}")
_IDENTITY = re.compile(r"(?:02|03)[0-9a-f]{64}")
MAX_DIRECT_FRAME_BYTES = 2 * DEFAULT_TRANSACTION_BYTES + 65_536
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS peer_event_objects (
           digest TEXT PRIMARY KEY, body BLOB NOT NULL
       ) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS peer_event_deliveries (
           scope TEXT NOT NULL, sender TEXT NOT NULL, recipient TEXT NOT NULL, message_id TEXT NOT NULL,
           reference BLOB NOT NULL, object_digest TEXT REFERENCES peer_event_objects(digest), receipt BLOB,
           PRIMARY KEY(scope, sender, recipient, message_id),
           CHECK(receipt IS NULL OR object_digest IS NOT NULL)
       ) WITHOUT ROWID""",
    """CREATE INDEX IF NOT EXISTS peer_event_inbox_pending
       ON peer_event_deliveries(scope, recipient, sender, message_id) WHERE receipt IS NULL""",
    """CREATE INDEX IF NOT EXISTS peer_event_delivery_digest
       ON peer_event_deliveries(scope, message_id) WHERE object_digest IS NOT NULL""",
)


def _match(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def _key(sender, message_id):
    if not _match(_IDENTITY, sender) or not _match(_HASH, message_id):
        raise ValueError("expected a canonical peer identity and message digest")


def _canonical(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False)


def direct_peer_scope(chain_config, topic):
    """Build the topic from operator-approved direct namespace settings."""
    point = chain_config["root_outpoint"]
    labels = topic.split(".") if type(topic) is str else ()
    if (chain_config["profile"] != DIRECT_PROFILE or chain_config["rules"] != DIRECT_RULES
            or not _match(_HASH, chain_config["chain"]) or not _match(_HASH, point["txid"])
            or type(point["vout"]) is not int or not 0 <= point["vout"] <= 0xFFFFFFFF
            or not 1 <= len(labels) <= 2 or not all(LABEL.fullmatch(label) for label in labels)):
        raise ValueError("expected an approved direct namespace and a canonical topic")
    return {"network": chain_config["chain"], "namespace": f'{point["txid"]}:{point["vout"]}',
            "rules": chain_config["rules"], "topic": topic}


class PeerEventInbox:
    """Keep mailbox delivery and verified chain observation as separate durable steps."""

    def __init__(self, path, wasm, *, scope, identity, peers, verifier, max_event_bytes=MAX_DIRECT_FRAME_BYTES):
        if not _match(_IDENTITY, identity):
            raise ValueError("expected a canonical local MessageBox identity")
        if type(max_event_bytes) is not int or not 0 < max_event_bytes <= MAX_DIRECT_FRAME_BYTES:
            raise ValueError("invalid chain event byte limit")
        self.path = os.fspath(path)
        if self.path in ("", b"", ":memory:", b":memory:"):
            raise ValueError("a durable chain event database path is required")
        self.wasm, self.identity, self.verifier = wasm, identity, verifier
        verifier_config = {"profile": DIRECT_PROFILE, "rules": verifier.rules,
                           "chain": verifier.chain, "root_outpoint": verifier.root_outpoint}
        if scope != direct_peer_scope(verifier_config, scope["topic"]):
            raise ValueError("chain event topic does not bind the local verifier")
        self.scope = dict(scope)
        self.scope_key = _canonical(self.scope)
        self.peers = frozenset(peers)
        if identity in self.peers or any(not _match(_IDENTITY, peer) for peer in self.peers):
            raise ValueError("expected distinct configured MessageBox peer identities")
        self.max_event_bytes = max_event_bytes
        with closing(self._connect()) as db, db:
            for statement in _SCHEMA:
                db.execute(statement)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
        except BaseException:
            db.close()
            raise
        return db

    def _peer(self, identity):
        if not _match(_IDENTITY, identity) or identity not in self.peers:
            raise ValueError("unconfigured authenticated chain event peer")

    def _pack(self, payload):
        with WasmSession(self.wasm.manifest, self.wasm.manifest_sha256) as wasm:
            return pack_peer_message(wasm, payload)

    def _open(self, message, kind, sender):
        self._peer(sender)
        with WasmSession(self.wasm.manifest, self.wasm.manifest_sha256) as wasm:
            raw = open_peer_message(wasm, message)
        return raw, self._bound_frame(raw, kind, sender, self.identity)

    def _bound_frame(self, raw, kind, sender, recipient):
        frame = decode_frame(raw, kind)
        if (frame["scope"], frame["sender"], frame["recipient"]) != (self.scope, sender, recipient):
            raise ValueError("peer chain frame does not bind the local topic and authenticated endpoints")
        return frame["body"]

    def _row(self, db, sender, recipient, message_id):
        return db.execute(
            """SELECT reference, object_digest, receipt FROM peer_event_deliveries
               WHERE scope = ? AND sender = ? AND recipient = ? AND message_id = ?""",
            (self.scope_key, sender, recipient, message_id),
        ).fetchone()

    def _stage(self, db, sender, recipient, message_id, reference):
        db.execute("""INSERT OR IGNORE INTO peer_event_deliveries(scope, sender, recipient, message_id, reference)
                      VALUES (?, ?, ?, ?, ?)""", (self.scope_key, sender, recipient, message_id, reference))
        row = self._row(db, sender, recipient, message_id)
        if row is None or row[0] != reference:
            raise ValueError("peer advertised conflicting references for the same frame digest")

    def _admit(self, db, sender, recipient, message_id, event, receipt):
        body = _canonical(event).encode("ascii")
        digest = sha256(body).hexdigest()
        db.execute("INSERT OR IGNORE INTO peer_event_objects(digest, body) VALUES (?, ?)", (digest, body))
        if db.execute("SELECT body FROM peer_event_objects WHERE digest = ?", (digest,)).fetchone() != (body,):
            raise ValueError("stored chain event body differs from the verified bytes")
        db.execute("""UPDATE peer_event_deliveries SET object_digest = ?, receipt = COALESCE(receipt, ?)
                      WHERE scope = ? AND sender = ? AND recipient = ? AND message_id = ?""",
                   (digest, receipt, self.scope_key, sender, recipient, message_id))

    def queue(self, event, recipient):
        """Verify and retain an event frame before emitting a BTP reference to it."""
        self._peer(recipient)
        raw = encode_frame(self.scope, "event", self.identity, recipient, event)
        if len(raw) > self.max_event_bytes:
            raise ValueError("chain event exceeds the configured frame limit")
        event = decode_frame(raw, "event")["body"]
        transaction = bytes.fromhex(event["transaction_hex"])
        identity = {"txid": sha256(sha256(transaction).digest()).digest()[::-1].hex(),
                    "block_hash": event["block_hash"]}
        self.verifier.verify(event, identity)
        message_id = sha256(raw).hexdigest()
        reference = encode_frame(self.scope, "event-ref", self.identity, recipient, {
            "message_id": message_id, "payload_bytes": len(raw), "event": identity,
        })
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._stage(db, self.identity, recipient, message_id, reference)
            self._admit(db, self.identity, recipient, message_id, event, None)
        return self._pack(reference)

    def announcement(self, recipient, message_id):
        """Rebuild a queued outgoing BTP reference from the durable outbox."""
        return self._pack(self._outgoing_reference(recipient, message_id))

    def _outgoing_reference(self, recipient, message_id):
        _key(recipient, message_id)
        self._peer(recipient)
        with closing(self._connect()) as db:
            row = self._row(db, self.identity, recipient, message_id)
        if row is None or row[1] is None:
            raise ValueError("chain event is missing from the outbox")
        return row[0]

    def outgoing(self, recipient, message_id):
        """Recover the exact body and announcement for an approved confirmation."""
        raw = self._outgoing_reference(recipient, message_id)
        claim = self._bound_frame(raw, "event-ref", self.identity, recipient)
        if not self.verifier.may_confirm(claim["event"]["block_hash"]):
            return None
        body = self.fetch(message_id, claim["payload_bytes"])
        if body is None:
            raise ValueError("queued event body is unavailable")
        return self._pack(raw), body

    def fetch(self, message_id, size):
        """Rebuild a verified immutable event frame from one stored chain observation."""
        if not _match(_HASH, message_id) or type(size) is not int or not 0 < size <= self.max_event_bytes:
            raise ValueError("invalid chain event digest or size")
        with closing(self._connect()) as db:
            row = db.execute(
                """SELECT sender, recipient, body FROM peer_event_deliveries AS delivery
                   JOIN peer_event_objects AS event ON event.digest = delivery.object_digest
                   WHERE scope = ? AND message_id = ? LIMIT 1""", (self.scope_key, message_id),
            ).fetchone()
        if row is None:
            return None
        sender, recipient, body = row
        raw = encode_frame(self.scope, "event", sender, recipient, json.loads(body))
        if len(raw) != size or sha256(raw).hexdigest() != message_id:
            raise ValueError("stored chain event does not match the requested frame")
        return raw

    def stage(self, message, *, authenticated_sender):
        """Persist a reference before the caller acknowledges mailbox delivery."""
        raw, body = self._open(message, "event-ref", authenticated_sender)
        return self._stage_reference(raw, body, authenticated_sender)

    def receive_message(self, message, *, authenticated_sender):
        """Open one authenticated mailbox message and durably apply its wire kind."""
        raw, body = self._open(message, None, authenticated_sender)
        kind = decode_frame(raw)["kind"]
        if kind == "event-ref":
            return self._stage_reference(raw, body, authenticated_sender)
        if kind == "admitted":
            return self._record_receipt(raw, body, authenticated_sender)
        raise ValueError("expected a peer event reference or application receipt")

    def _stage_reference(self, raw, body, authenticated_sender):
        if body["payload_bytes"] > self.max_event_bytes:
            raise ValueError("advertised chain event exceeds the configured frame limit")
        message_id = body["message_id"]
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._stage(db, authenticated_sender, self.identity, message_id, raw)
        return {"status": "staged", "sender": authenticated_sender, "message_id": message_id}

    def pending(self, limit=32, *, after=None):
        """Page through unverified incoming offers, including after restart."""
        return self._pending("sender", "recipient", limit, after)

    def pending_outgoing(self, limit=32, *, after=None):
        """Page through outgoing offers that still need an application receipt."""
        return self._pending("recipient", "sender", limit, after)

    def _pending(self, peer, local, limit, after):
        if type(limit) is not int or not 1 <= limit <= 256:
            raise ValueError("invalid pending chain event page limit")
        if after is None:
            after = ("", "")
        else:
            _key(*after)
        with closing(self._connect()) as db:
            rows = db.execute(
                f"""SELECT {peer}, message_id FROM peer_event_deliveries
                    WHERE scope = ? AND {local} = ? AND receipt IS NULL AND ({peer}, message_id) > (?, ?)
                    ORDER BY {peer}, message_id LIMIT ?""", (self.scope_key, self.identity, *after, limit),
            ).fetchall()
        return [{peer: identity, "message_id": message_id} for identity, message_id in rows]

    def _application(self, sender, message_id):
        _key(sender, message_id)
        self._peer(sender)
        with closing(self._connect()) as db:
            row = self._row(db, sender, self.identity, message_id)
        if row is None:
            raise ValueError("chain event reference has not been staged")
        reference, _, receipt = row
        claim = self._bound_frame(reference, "event-ref", sender, self.identity)
        expected = encode_frame(self.scope, "admitted", self.identity, sender, {
            "message_id": message_id, "event": claim["event"],
        })
        if receipt is not None and receipt != expected:
            raise ValueError("stored chain observation receipt differs from the reference")
        return reference, claim, expected, receipt

    def application_receipt(self, sender, message_id):
        """Return a durable historical receipt without fetching or trusting a fresh view."""
        _, _, _, receipt = self._application(sender, message_id)
        return None if receipt is None else self._pack(receipt)

    def pending_confirmation(self, sender, message_id):
        """Return the exact confirmed-transaction claim if admission is pending."""
        _, claim, _, receipt = self._application(sender, message_id)
        if receipt is None:
            event = claim["event"]
            return event["txid"], event["block_hash"]
        return None

    def apply(self, sender, message_id, *, fetch, spent_outpoint):
        """Admit a confirmed observation or recover its exact historical receipt."""
        receipt, _ = self.apply_observation(sender, message_id, fetch=fetch, spent_outpoint=spent_outpoint)
        return receipt

    def apply_observation(self, sender, message_id, *, fetch, spent_outpoint, position=None):
        """Return the application receipt and whether this call first admitted the event."""
        reference, claim, expected, receipt = self._application(sender, message_id)
        if receipt is not None:
            return self._pack(receipt), False

        size = claim["payload_bytes"]
        if size > self.max_event_bytes:
            raise ValueError("staged chain event exceeds the configured frame limit")
        if spent_outpoint is None:
            raise ValueError("an approved previous Lease outpoint is required for admission")
        if not self.verifier.may_confirm(claim["event"]["block_hash"]):
            raise ValueError("event confirmation is outside the locally approved view")
        raw = fetch(message_id, size)
        if type(raw) is not bytes or len(raw) != size or sha256(raw).hexdigest() != message_id:
            raise ValueError("fetched chain event does not match the exact advertised frame")
        event = self._bound_frame(raw, "event", sender, self.identity)
        if position is not None and event["position"] != position:
            raise ValueError("event position differs from the committed Lease lineage")
        self.verifier.verify(event, claim["event"], spent_outpoint=spent_outpoint)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._stage(db, sender, self.identity, message_id, reference)
            _, _, stored_receipt = self._row(db, sender, self.identity, message_id)
            if stored_receipt not in (None, expected):
                raise ValueError("stored chain observation receipt differs from the reference")
            if stored_receipt is None:
                self._admit(db, sender, self.identity, message_id, event, expected)
        return self._pack(expected), stored_receipt is None

    def receive_receipt(self, message, *, authenticated_sender):
        """Acknowledge an outgoing reference with the exact authenticated application receipt."""
        raw, body = self._open(message, "admitted", authenticated_sender)
        return self._record_receipt(raw, body, authenticated_sender)

    def _record_receipt(self, raw, body, authenticated_sender):
        message_id = body["message_id"]
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(db, self.identity, authenticated_sender, message_id)
            if row is None or row[1] is None:
                raise ValueError("application receipt does not identify a queued chain event")
            claim = self._bound_frame(row[0], "event-ref", self.identity, authenticated_sender)
            if claim["event"] != body["event"] or row[2] not in (None, raw):
                raise ValueError("application receipt does not bind the queued confirmation")
            db.execute("""UPDATE peer_event_deliveries SET receipt = ?
                          WHERE scope = ? AND sender = ? AND recipient = ? AND message_id = ?""",
                       (raw, self.scope_key, self.identity, authenticated_sender, message_id))
        return {"status": "acknowledged", "recipient": authenticated_sender, "message_id": message_id}
