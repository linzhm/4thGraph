"""Durable inventory for signed Zone archives already verified by a service."""

from contextlib import closing
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
import re
import sqlite3


MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_REFERENCE_BYTES = 1024
MAX_NOTICE_BYTES = 4096
REFERENCE_SCHEMA = "yns.signed-zone-ref/1"
_HASH = re.compile(r"[0-9a-f]{64}")
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_SCHEMAS = (
    """CREATE TABLE IF NOT EXISTS signed_zone_heads (
           scope TEXT PRIMARY KEY,
           sequence INTEGER NOT NULL,
           snapshot_digest TEXT NOT NULL,
           conflicted INTEGER NOT NULL CHECK(conflicted IN (0, 1))
       ) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS signed_zone_objects (
           object_digest TEXT PRIMARY KEY,
           size INTEGER NOT NULL CHECK(size = length(payload)),
           payload BLOB NOT NULL
       ) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS signed_zone_views (
           scope TEXT NOT NULL REFERENCES signed_zone_heads(scope),
           domain TEXT NOT NULL,
           target TEXT NOT NULL,
           height INTEGER NOT NULL,
           sequence INTEGER NOT NULL,
           snapshot_digest TEXT NOT NULL,
           object_digest TEXT NOT NULL REFERENCES signed_zone_objects(object_digest),
           PRIMARY KEY(scope, target, height)
       ) WITHOUT ROWID""",
    """CREATE INDEX IF NOT EXISTS signed_zone_domain_views
       ON signed_zone_views(domain, target, height)""",
    """CREATE TABLE IF NOT EXISTS signed_zone_cas_receipts (
           baseline BLOB NOT NULL,
           result BLOB NOT NULL,
           PRIMARY KEY(baseline, result)
       ) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS signed_zone_notices (
           origin TEXT NOT NULL,
           notice_id TEXT NOT NULL,
           payload BLOB NOT NULL,
           reference BLOB NOT NULL,
           target TEXT NOT NULL,
           height INTEGER NOT NULL,
           applied_object TEXT REFERENCES signed_zone_objects(object_digest),
           PRIMARY KEY(origin, notice_id)
       ) WITHOUT ROWID""",
    """CREATE INDEX IF NOT EXISTS signed_zone_pending_notices
       ON signed_zone_notices(target, height, origin, notice_id) WHERE applied_object IS NULL""",
)
_READY = """
SELECT v.scope, v.target, v.height, v.sequence, v.snapshot_digest, v.domain, v.object_digest, o.size
FROM signed_zone_views v
JOIN signed_zone_heads h ON v.scope = h.scope AND v.sequence = h.sequence
                        AND v.snapshot_digest = h.snapshot_digest AND h.conflicted = 0
JOIN signed_zone_objects o ON v.object_digest = o.object_digest
"""


def _hash(value, field):
    if type(value) is not str or _HASH.fullmatch(value) is None:
        raise ValueError(f"{field} must be a lowercase 32-byte hex digest")


def _domain(value):
    labels = value.split(".") if type(value) is str else ()
    if len(labels) != 2 or not all(_LABEL.fullmatch(label) for label in labels):
        raise ValueError("expected a canonical two-label delegated Zone apex")


def _integer(value, field, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"invalid {field}")


def _view(target, height):
    _hash(target, "selected block hash")
    _integer(height, "selected block height", 0, 2**32 - 1)


def _notice_key(origin, notice_id):
    if type(origin) is not str or not origin.isprintable() or not 0 < len(origin.encode("utf-8")) <= 256:
        raise ValueError("expected a bounded notice origin")
    _hash(notice_id, "notice digest")


@dataclass(frozen=True)
class VerifiedArchive:
    """The caller's local verification result, separate from any peer claim."""

    scope: str
    target: str
    height: int
    sequence: int
    snapshot_digest: str
    domain: str

    def __post_init__(self):
        _hash(self.scope, "snapshot scope")
        _hash(self.snapshot_digest, "snapshot digest")
        _view(self.target, self.height)
        _domain(self.domain)
        _integer(self.sequence, "snapshot sequence", 1, 2**53 - 1)


@dataclass(frozen=True)
class ArchiveRef(VerifiedArchive):
    """A bounded notification or inventory tip identifying exact archive bytes."""

    object_digest: str
    size: int

    def __post_init__(self):
        super().__post_init__()
        _hash(self.object_digest, "archive object digest")
        _integer(self.size, "archive size", 1, MAX_ARCHIVE_BYTES)

    def encode(self):
        fields = {"schema": REFERENCE_SCHEMA, **asdict(self)}
        return json.dumps(fields, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("ascii")

    @classmethod
    def decode(cls, raw):
        if type(raw) is not bytes or not 0 < len(raw) <= MAX_REFERENCE_BYTES:
            raise ValueError("expected a bounded archive reference")
        try:
            fields = json.loads(raw.decode("ascii"))
            if type(fields) is not dict or fields.pop("schema", None) != REFERENCE_SCHEMA:
                raise ValueError("unrecognized archive reference")
            reference = cls(**fields)
        except (TypeError, ValueError, RecursionError) as error:
            raise ValueError("invalid archive reference") from error
        if reference.encode() != raw:
            raise ValueError("archive reference is not canonical")
        return reference


@dataclass(frozen=True)
class PublishResult:
    status: str
    reference: ArchiveRef | None


class SignedZoneStore:
    """Publish per-view archives and maintain one watermarked head per scope.

    Use one store per locally configured namespace. The verifier is responsible
    for independently checking the selected chain view and UTC window. A store
    lookup returns evidence, which still needs to be valid for the recipient's
    current view and time. Retained objects are available by exact content hash.
    """

    def __init__(self, path, *, max_archive_bytes=MAX_ARCHIVE_BYTES):
        _integer(max_archive_bytes, "archive byte limit", 1, MAX_ARCHIVE_BYTES)
        self.max_archive_bytes = max_archive_bytes
        self.path = os.fspath(path)
        if self.path in ("", b"", ":memory:", b":memory:"):
            raise ValueError("a durable archive database path is required")
        with closing(self._connect()) as db, db:
            for schema in _SCHEMAS:
                db.execute(schema)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
        except BaseException:
            db.close()
            raise
        return db

    @staticmethod
    def _inventory(db, scope, target, height):
        row = db.execute(_READY + "WHERE v.scope = ? AND v.target = ? AND v.height = ?",
                         (scope, target, height)).fetchone()
        return None if row is None else ArchiveRef(*row)

    def inventory(self, scope, target, height):
        """Get the latest verified snapshot for this scope at exactly this view."""
        _hash(scope, "snapshot scope")
        _view(target, height)
        with closing(self._connect()) as db:
            return self._inventory(db, scope, target, height)

    def discover(self, domain, target, height):
        """Get a ready reference for a name before the peer knows its scope."""
        _domain(domain)
        _view(target, height)
        with closing(self._connect()) as db:
            rows = db.execute(_READY + "WHERE v.domain = ? AND v.target = ? AND v.height = ? LIMIT 2",
                              (domain, target, height)).fetchall()
        if len(rows) > 1:
            raise ValueError("multiple verified scopes for one name and view")
        return None if not rows else ArchiveRef(*rows[0])

    def fetch(self, object_digest, size):
        """Retrieve exactly one retained object by digest and claimed size."""
        _hash(object_digest, "archive object digest")
        _integer(size, "archive size", 1, self.max_archive_bytes)
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT payload FROM signed_zone_objects WHERE object_digest = ? AND size = ?",
                (object_digest, size),
            ).fetchone()
        if row is None:
            return None
        raw = row[0]
        if len(raw) != size or sha256(raw).hexdigest() != object_digest:
            raise ValueError("stored object does not match its content address")
        return raw

    @staticmethod
    def _read_notice(db, origin, notice_id):
        row = db.execute(
            """SELECT payload, reference, target, height, applied_object FROM signed_zone_notices
               WHERE origin = ? AND notice_id = ?""",
            (origin, notice_id),
        ).fetchone()
        if row is None:
            return None
        payload, raw_reference, target, height, applied_object = row
        if (type(payload) is not bytes or not 0 < len(payload) <= MAX_NOTICE_BYTES
                or sha256(payload).hexdigest() != notice_id):
            raise ValueError("stored notice does not bind its exact payload")
        reference = ArchiveRef.decode(raw_reference)
        if ((target, height) != (reference.target, reference.height)
                or applied_object not in (None, reference.object_digest)):
            raise ValueError("stored notice differs from its archive reference")
        return payload, reference, applied_object is not None

    def stage_notice(self, origin, payload, reference):
        """Durably stage exact bytes from an origin authenticated by the caller."""
        if type(payload) is not bytes or not 0 < len(payload) <= MAX_NOTICE_BYTES:
            raise ValueError("expected a bounded notice payload")
        if type(reference) is not ArchiveRef or reference.size > self.max_archive_bytes:
            raise ValueError("notice requires a bounded ArchiveRef")
        notice_id = sha256(payload).hexdigest()
        _notice_key(origin, notice_id)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """INSERT INTO signed_zone_notices(origin, notice_id, payload, reference, target, height)
                   VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(origin, notice_id) DO NOTHING""",
                (origin, notice_id, payload, reference.encode(), reference.target, reference.height),
            )
            staged = self._read_notice(db, origin, notice_id)
            if staged is None or staged[:2] != (payload, reference):
                raise ValueError("stored notice differs from the staged payload and reference")
        return {"status": "staged", "origin": origin, "notice_id": notice_id}

    def read_notice(self, origin, notice_id):
        """Return retained notice bytes, reference and historical applied flag."""
        _notice_key(origin, notice_id)
        with closing(self._connect()) as db:
            return self._read_notice(db, origin, notice_id)

    def pending_notices(self, target, height, limit=32, *, after=None):
        """List staged, unapplied notice keys for exactly the requested view."""
        _view(target, height)
        _integer(limit, "pending notice limit", 1, 256)
        if after is None:
            after = ("", "")
        else:
            _notice_key(*after)
        with closing(self._connect()) as db:
            rows = db.execute(
                """SELECT origin, notice_id FROM signed_zone_notices
                   WHERE target = ? AND height = ? AND applied_object IS NULL
                     AND (origin, notice_id) > (?, ?)
                   ORDER BY origin, notice_id LIMIT ?""",
                (target, height, *after, limit),
            ).fetchall()
        for origin, notice_id in rows:
            _notice_key(origin, notice_id)
        return [{"origin": origin, "notice_id": notice_id} for origin, notice_id in rows]

    @staticmethod
    def _mark_notice_applied(db, notice, actual, raw):
        if notice is None:
            return
        stored = db.execute(
            "SELECT payload FROM signed_zone_objects WHERE object_digest = ? AND size = ?",
            (actual.object_digest, actual.size),
        ).fetchone()
        if stored is None or stored[0] != raw:
            raise ValueError("notice requires the exact retained archive bytes")
        updated = db.execute(
            "UPDATE signed_zone_notices SET applied_object = ? WHERE origin = ? AND notice_id = ?",
            (actual.object_digest, *notice),
        )
        if updated.rowcount != 1:
            raise ValueError("staged notice could not be marked applied")

    def publish(self, raw, verify, *, reference=None, baseline=None, notice=None):
        """Validate exact bytes before atomically admitting them to the inventory.

        The supplied verifier must be free of database publication side effects.
        It returns VerifiedArchive only after checking the entire archive against
        the local trust and view configuration, never just the peer reference.

        When baseline is an ArchiveRef, compare the complete current per-view
        head inside the same write transaction. A mismatch makes no changes.
        An exact retry may return duplicate after the baseline has advanced only
        if a durable receipt ties those exact references and the retained bytes
        match. Omitting baseline keeps the ordinary mirror-import semantics.

        With a notice key, require the exact staged reference and save its
        application in the same transaction as archive admission.
        """
        if type(raw) is not bytes or not 0 < len(raw) <= self.max_archive_bytes:
            raise ValueError("expected a bounded signed Zone archive")
        if notice is not None:
            if type(notice) is not tuple or len(notice) != 2 or type(reference) is not ArchiveRef:
                raise ValueError("notice requires an origin, notice digest and exact ArchiveRef")
            _notice_key(*notice)
        object_digest = sha256(raw).hexdigest()
        if reference is not None and (type(reference) is not ArchiveRef
                                      or (reference.object_digest, reference.size) != (object_digest, len(raw))):
            raise ValueError("archive bytes do not match the advertised digest and size")
        verified = verify(raw)
        if type(verified) is not VerifiedArchive:
            raise ValueError("archive requires a local verification result")
        actual = ArchiveRef(**asdict(verified), object_digest=object_digest, size=len(raw))
        if reference is not None and reference != actual:
            raise ValueError("advertised archive reference differs from verification")
        if baseline is not None:
            if type(baseline) is not ArchiveRef:
                raise ValueError("CAS baseline must be a complete ArchiveRef")
            if ((baseline.scope, baseline.domain, baseline.target, baseline.height)
                    != (actual.scope, actual.domain, actual.target, actual.height)):
                raise ValueError("CAS baseline must match the verified scope and view")

        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if notice is not None:
                staged = self._read_notice(db, *notice)
                if staged is None or staged[1] != actual:
                    raise ValueError("staged notice does not name the verified archive")
            if baseline is not None:
                selected = self._inventory(db, actual.scope, actual.target, actual.height)
                if selected == actual:
                    stored = db.execute("SELECT payload FROM signed_zone_objects WHERE object_digest = ? AND size = ?",
                                        (actual.object_digest, actual.size)).fetchone()
                    if stored is None or stored[0] != raw:
                        raise ValueError("stored archive bytes differ from verified reference")
                    if baseline == actual or db.execute(
                            "SELECT 1 FROM signed_zone_cas_receipts WHERE baseline = ? AND result = ?",
                            (baseline.encode(), actual.encode())).fetchone() is not None:
                        self._mark_notice_applied(db, notice, actual, raw)
                        return PublishResult("duplicate", actual)
                if selected != baseline:
                    return PublishResult("cas_mismatch", None)
                if actual.sequence == baseline.sequence and actual.snapshot_digest == baseline.snapshot_digest:
                    return PublishResult("different_archive", None)
            head = db.execute("SELECT sequence, snapshot_digest, conflicted FROM signed_zone_heads WHERE scope = ?",
                              (actual.scope,)).fetchone()
            if head is not None and actual.sequence < head[0]:
                return PublishResult("rollback", None)
            if head is not None and actual.sequence == head[0]:
                if head[2]:
                    return PublishResult("conflict", None)
                if actual.snapshot_digest != head[1]:
                    db.execute("UPDATE signed_zone_heads SET conflicted = 1 WHERE scope = ?", (actual.scope,))
                    return PublishResult("conflict", None)
                selected = self._inventory(db, actual.scope, actual.target, actual.height)
                if selected is not None:
                    if selected == actual:
                        self._mark_notice_applied(db, notice, actual, raw)
                    return PublishResult("duplicate", selected)

            db.execute("""INSERT INTO signed_zone_objects(object_digest, size, payload) VALUES (?, ?, ?)
                          ON CONFLICT(object_digest) DO NOTHING""", (actual.object_digest, actual.size, raw))
            if baseline is not None:
                stored = db.execute("SELECT payload FROM signed_zone_objects WHERE object_digest = ? AND size = ?",
                                    (actual.object_digest, actual.size)).fetchone()
                if stored is None or stored[0] != raw:
                    raise ValueError("stored archive bytes differ from verified reference")
            db.execute("""INSERT INTO signed_zone_heads(scope, sequence, snapshot_digest, conflicted)
                          VALUES (?, ?, ?, 0)
                          ON CONFLICT(scope) DO UPDATE SET sequence = excluded.sequence,
                             snapshot_digest = excluded.snapshot_digest, conflicted = 0""",
                       (actual.scope, actual.sequence, actual.snapshot_digest))
            db.execute("""INSERT INTO signed_zone_views(scope, domain, target, height, sequence, snapshot_digest, object_digest)
                          VALUES (?, ?, ?, ?, ?, ?, ?)
                          ON CONFLICT(scope, target, height) DO UPDATE SET domain = excluded.domain,
                             sequence = excluded.sequence, snapshot_digest = excluded.snapshot_digest,
                             object_digest = excluded.object_digest""",
                       (actual.scope, actual.domain, actual.target, actual.height, actual.sequence,
                        actual.snapshot_digest, actual.object_digest))
            if baseline is not None:
                db.execute("INSERT OR IGNORE INTO signed_zone_cas_receipts(baseline, result) VALUES (?, ?)",
                           (baseline.encode(), actual.encode()))
            self._mark_notice_applied(db, notice, actual, raw)
            return PublishResult("accepted", actual)
