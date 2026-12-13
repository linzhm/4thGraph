"""Persist the highest authenticated signed Zone snapshot observed locally."""

from contextlib import closing
from dataclasses import dataclass
import math
import os
import re
import sqlite3


_HASH = re.compile(r"[0-9a-f]{64}")
_MAX_SEQUENCE = (1 << 64) - 1
_SCHEMA = """
CREATE TABLE IF NOT EXISTS signed_zone_watermarks (
    scope BLOB PRIMARY KEY NOT NULL CHECK(typeof(scope) = 'blob' AND length(scope) = 32),
    sequence BLOB NOT NULL CHECK(typeof(sequence) = 'blob' AND length(sequence) = 8),
    digest BLOB NOT NULL CHECK(typeof(digest) = 'blob' AND length(digest) = 32),
    conflicted INTEGER NOT NULL CHECK(conflicted IN (0, 1))
) WITHOUT ROWID
"""


def _hash(value, field):
    if type(value) is not str or _HASH.fullmatch(value) is None:
        raise ValueError(f"{field} must be a lowercase 32-byte hex digest")
    return bytes.fromhex(value)


@dataclass(frozen=True)
class Watermark:
    sequence: int
    digest: str
    conflicted: bool


class SnapshotWatermarks:
    """Store one monotonic sequence per independently authenticated scope.

    Callers supply a digest of the signed scope and a digest of the canonical
    snapshot payload. Both must be derived from fully verified material. This
    store deliberately retains history beyond TTL or UTC expiration. It cannot
    discover a snapshot that no source has provided.
    """

    def __init__(self, path):
        self.path = os.fspath(path)
        if self.path in ("", b"", ":memory:", b":memory:"):
            raise ValueError("a durable snapshot watermark database path is required")
        with closing(self._connect()) as db, db:
            db.execute(_SCHEMA)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute("PRAGMA synchronous=FULL")
        except BaseException:
            db.close()
            raise
        return db

    @staticmethod
    def _read(db, scope):
        return db.execute(
            "SELECT sequence, digest, conflicted FROM signed_zone_watermarks WHERE scope = ?", (scope,)
        ).fetchone()

    def lookup(self, scope):
        """Read the current watermark without recording a new observation."""
        scope = _hash(scope, "scope")
        with closing(self._connect()) as db:
            row = self._read(db, scope)
        if row is None:
            return None
        sequence, digest, conflicted = row
        return Watermark(int.from_bytes(sequence, "big"), digest.hex(), bool(conflicted))

    def observe(self, scope, sequence, digest):
        """Return accepted, duplicate, rollback or conflict after a durable check.

        Two different payloads at one sequence quarantine that sequence even if
        one had previously been accepted. A higher authenticated sequence clears
        the conflict. UInt64 is kept as big-endian bytes to avoid SQLite's
        signed 64-bit integer limit.
        """
        return self._observe(scope, sequence, digest)

    def observe_guarded(self, scope, sequence, digest, *, guard):
        """Observe under a host-owned guard, rolling back if it rejects.

        The caller must hold its view-generation lock across this whole call;
        this database has no independent knowledge of the selected view.
        """
        if not callable(guard):
            raise ValueError("admission guard required")
        return self._observe(scope, sequence, digest, guard=guard)

    def select_guarded(self, scope, candidates, *, guard):
        """Select and commit the highest verified candidate in one transaction.

        Candidates contain (sequence, digest), not evidence; the trusted caller
        verifies them. An equal-sequence equivocation quarantines that sequence.
        The guard rechecks the host view and candidate validity around the write.
        """
        scope = _hash(scope, "scope")
        if not callable(guard):
            raise ValueError("admission guard required")
        values = []
        for sequence, digest in candidates:
            if type(sequence) is not int or not 0 <= sequence <= _MAX_SEQUENCE:
                raise ValueError("snapshot sequence must be an unsigned 64-bit integer")
            values.append((sequence.to_bytes(8, "big"), _hash(digest, "snapshot digest")))
        if not values:
            raise ValueError("at least one candidate is required")
        highest = max(sequence for sequence, _ in values)
        digests = {digest for sequence, digest in values if sequence == highest}
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            guard()
            prior = self._read(db, scope)
            if prior is not None and highest < prior[0]:
                result = ("rollback", None, None)
            else:
                if prior is not None and highest == prior[0]:
                    digests.add(prior[1])
                conflict = len(digests) > 1 or (prior is not None and highest == prior[0] and prior[2])
                selected = min(digests)
                status = "conflict" if conflict else ("duplicate" if prior is not None
                         and highest == prior[0] else "accepted")
                db.execute(
                    """INSERT INTO signed_zone_watermarks(scope, sequence, digest, conflicted)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT(scope) DO UPDATE SET
                         sequence = excluded.sequence, digest = excluded.digest, conflicted = excluded.conflicted""",
                    (scope, highest, selected, int(conflict)),
                )
                result = (status, int.from_bytes(highest, "big"), None if conflict else selected.hex())
            guard()
            return result

    def _observe(self, scope, sequence, digest, *, guard=None):
        scope = _hash(scope, "scope")
        digest = _hash(digest, "snapshot digest")
        if type(sequence) is not int or not 0 <= sequence <= _MAX_SEQUENCE:
            raise ValueError("snapshot sequence must be an unsigned 64-bit integer")
        sequence = sequence.to_bytes(8, "big")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if guard is not None:
                guard()
            prior = self._read(db, scope)
            if prior is not None and sequence < prior[0]:
                status = "rollback"
            elif prior is not None and sequence == prior[0]:
                if prior[2]:
                    status = "conflict"
                elif digest == prior[1]:
                    status = "duplicate"
                else:
                    db.execute("UPDATE signed_zone_watermarks SET conflicted = 1 WHERE scope = ?", (scope,))
                    status = "conflict"
            else:
                db.execute(
                    """INSERT INTO signed_zone_watermarks(scope, sequence, digest, conflicted)
                       VALUES (?, ?, ?, 0)
                       ON CONFLICT(scope) DO UPDATE SET
                         sequence = excluded.sequence, digest = excluded.digest, conflicted = 0""",
                    (scope, sequence, digest),
                )
                status = "accepted"
            if guard is not None:
                guard()
            return status


def signed_cache_ttl(advertised_ttl, *, not_after, time_upper):
    """Clip a relative cache TTL to the conservative remaining UTC interval.

    The caller verifies the UTC window, checks it on every cache hit and
    recomputes the minimum of all applicable authorization deadlines before
    calling this helper. Zero disables caching, even if the result can still
    be used immediately.
    """
    if type(advertised_ttl) is not int or advertised_ttl < 0:
        raise ValueError("TTL must be a nonnegative whole number of seconds")
    if (type(not_after) is not int or not_after < 0 or type(time_upper) not in (int, float)
            or (type(time_upper) is float and not math.isfinite(time_upper)) or time_upper < 0):
        raise ValueError("expected an absolute UTC deadline and a finite UTC upper bound")
    return max(0, min(advertised_ttl, not_after - math.ceil(time_upper)))
