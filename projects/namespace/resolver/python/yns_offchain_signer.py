"""Prepare immutable signed Zone snapshots using durable local signer state."""

from argparse import ArgumentParser
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3

from yns_offchain_wire import (
    MAX_INTEGER, _snapshot_body, canonical, compressed_public_key, parse_policy,
    sign_snapshot, verify_authorization, verify_signed_zone,
)


_SCHEMA = f"""
CREATE TABLE signed_zone_publications (
    scope BLOB NOT NULL CHECK(typeof(scope) = 'blob' AND length(scope) = 32),
    sequence INTEGER NOT NULL CHECK(typeof(sequence) = 'integer' AND sequence BETWEEN 1 AND {MAX_INTEGER}),
    publication_id BLOB NOT NULL CHECK(typeof(publication_id) = 'blob' AND length(publication_id) = 16),
    intent BLOB NOT NULL CHECK(typeof(intent) = 'blob' AND length(intent) = 32),
    snapshot BLOB NOT NULL CHECK(typeof(snapshot) = 'blob' AND length(snapshot) > 0),
    PRIMARY KEY (scope, sequence),
    UNIQUE (scope, publication_id)
) WITHOUT ROWID
"""

_FENCE_SCHEMA = f"""
CREATE TABLE signed_zone_fences (
    scope BLOB NOT NULL CHECK(typeof(scope) = 'blob' AND length(scope) = 32),
    publication_id BLOB NOT NULL CHECK(typeof(publication_id) = 'blob' AND length(publication_id) = 16),
    signed_sequence INTEGER CHECK(signed_sequence IS NULL OR
        (typeof(signed_sequence) = 'integer' AND signed_sequence BETWEEN 1 AND {MAX_INTEGER})),
    PRIMARY KEY (scope, publication_id)
) WITHOUT ROWID
"""


def _identity(policy_value, context, owner_hash160, authorization, publication_id, agent_key):
    if type(publication_id) is not str or re.fullmatch(r"[0-9a-f]{32}", publication_id) is None:
        raise ValueError("publication_id must be 16 bytes of lowercase hexadecimal")
    policy = parse_policy(policy_value)
    if compressed_public_key(agent_key) != policy["agent_pubkey"]:
        raise ValueError("private key does not match the authorized Zone signer")
    grant = verify_authorization(policy_value, context, owner_hash160, authorization)
    return policy, grant, bytes.fromhex(grant["scope"]), bytes.fromhex(publication_id)


def _baseline(value, scope):
    """Validate a caller-supplied conditional head; never infer one locally."""
    if value is None:
        return None
    if (type(value) is not dict or set(value) != {"scope", "sequence", "snapshot_digest"}
            or value["scope"] != scope or type(value["sequence"]) is not int
            or not 0 <= value["sequence"] <= MAX_INTEGER):
        raise ValueError("invalid conditional signer baseline")
    digest = value["snapshot_digest"]
    if value["sequence"] == 0:
        if digest is not None:
            raise ValueError("empty baseline must not have a snapshot digest")
    elif type(digest) is not str or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise ValueError("baseline snapshot digest must be lowercase 32-byte hex")
    return value["sequence"], digest


class SnapshotSigner:
    """Serialize snapshot preparation for signers using the same database.

    Provision with ``create`` before first use. A replacement opens the same
    durable state on a filesystem that supports SQLite locks. When the latest
    committed state cannot be recovered, start a new authenticated control
    scope. Independent databases and older copies cannot coordinate a stream.
    """

    def __init__(self, path):
        if os.fspath(path) in ("", ":memory:"):
            raise ValueError("a durable signer database path is required")
        self.path = Path(path).absolute()

    @classmethod
    def create(cls, path):
        signer = cls(path)
        os.close(os.open(signer.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        with closing(signer._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(_SCHEMA)
            db.execute(_FENCE_SCHEMA)
        return signer

    def _connect(self):
        if not self.path.is_file():
            raise FileNotFoundError(f"signer state unavailable: {self.path}")
        # Open read/write, without SQLite's usual implicit creation on restart.
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=10)
        try:
            db.execute("PRAGMA synchronous=FULL")
        except BaseException:
            db.close()
            raise
        return db

    def prepare(self, policy_value, context, owner_hash160, authorization, *, publication_id, zone_root,
                not_before, not_after, ttl, agent_key, time_low, time_high, baseline=None):
        """Commit one exact signed snapshot before returning it to the publisher.

        The caller supplies an independently authenticated control context, a
        UTC interval and a stable publication_id for this operation. Retries
        use the same ID and intent; a new operation needs a new ID even when
        restoring an older record set. Preparation does not establish
        confirmation, currentness or query availability.
        """
        policy, grant, scope, operation = _identity(policy_value, context, owner_hash160, authorization,
                                                     publication_id, agent_key)
        expected_head = _baseline(baseline, grant["scope"])
        fields = {"zone_root": zone_root, "not_before": not_before, "not_after": not_after, "ttl": ttl}
        # Use the validated body shape with a fixed sequence for the intent key.
        body = _snapshot_body(grant["authorization_digest"], sequence=1, **fields)
        intent = sha256(canonical(body)).digest()

        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            fenced = db.execute("SELECT 1 FROM signed_zone_fences WHERE scope = ? AND publication_id = ?",
                                (scope, operation)).fetchone()
            if fenced is not None:
                raise ValueError("publication has been fenced")
            prepared = db.execute(
                "SELECT sequence, intent, snapshot FROM signed_zone_publications WHERE scope = ? AND publication_id = ?",
                (scope, operation),
            ).fetchone()
            if prepared is None:
                latest = db.execute("SELECT sequence,snapshot FROM signed_zone_publications WHERE scope = ? "
                                    "ORDER BY sequence DESC LIMIT 1", (scope,)).fetchone()
                sequence = (latest[0] if latest else 0) + 1
                if expected_head is not None:
                    current = (0, None)
                    if latest is not None:
                        previous = json.loads(latest[1])
                        if canonical(previous) != latest[1] or type(previous) is not dict:
                            raise ValueError("latest signed snapshot is corrupt")
                        start = previous["body"]["not_before"]
                        checked = verify_signed_zone(policy_value, context, owner_hash160, authorization, previous,
                                                     kind=policy["record_types"][0], time_low=start, time_high=start)
                        if checked["scope"] != grant["scope"] or checked["sequence"] != latest[0]:
                            raise ValueError("latest signed snapshot differs from its stored scope or sequence")
                        current = checked["sequence"], checked["snapshot_digest"]
                    if current != expected_head:
                        raise ValueError("conditional signer baseline does not match latest signed snapshot")
                snapshot = sign_snapshot(authorization, sequence=sequence, agent_key=agent_key, **fields)
            else:
                sequence, previous_intent, raw = prepared
                if previous_intent != intent:
                    raise ValueError("publication_id is already bound to a different snapshot intent")
                snapshot = json.loads(raw)
                if canonical(snapshot) != raw:
                    raise ValueError("prepared snapshot differs from its durable intent")

            expected_body = body | {"sequence": sequence}
            if type(snapshot) is not dict or snapshot.get("body") != expected_body:
                raise ValueError("prepared snapshot differs from its durable intent")
            verify_signed_zone(policy_value, context, owner_hash160, authorization, snapshot,
                               kind=policy["record_types"][0], time_low=time_low, time_high=time_high)
            if prepared is None:
                raw = canonical(snapshot)
                db.execute(
                    "INSERT INTO signed_zone_publications(scope, sequence, publication_id, intent, snapshot) VALUES (?, ?, ?, ?, ?)",
                    (scope, sequence, operation, intent, raw),
                )
        # Both the first caller and retries receive the stored key ordering.
        return json.loads(raw)

    def lookup_fence(self, policy_value, context, owner_hash160, authorization, *, publication_id, agent_key):
        """Read an existing signer barrier without creating or changing one.

        None means this authorized scope and publication ID have no fence.
        Missing databases and old schemas remain errors. This local receipt is
        not a network delivery acknowledgement or proof of current authority.
        """
        _, _, scope, operation = _identity(policy_value, context, owner_hash160, authorization,
                                            publication_id, agent_key)
        with closing(self._connect()) as db:
            db.execute("BEGIN")
            # Do not mistake a partially provisioned signer for an absent fence.
            db.execute("SELECT scope,sequence,publication_id,intent,snapshot FROM signed_zone_publications LIMIT 0")
            db.execute("SELECT scope,publication_id,signed_sequence FROM signed_zone_fences LIMIT 0")
            row = db.execute("SELECT signed_sequence FROM signed_zone_fences WHERE scope=? AND publication_id=?",
                             (scope, operation)).fetchone()
            if row is None:
                return None
            sequence = row[0]
            if sequence is not None and (type(sequence) is not int or not 1 <= sequence <= MAX_INTEGER):
                raise ValueError("stored signer fence is corrupt")
            signed = db.execute("SELECT sequence FROM signed_zone_publications WHERE scope=? AND publication_id=?",
                                (scope, operation)).fetchone()
            if (None if signed is None else signed[0]) != sequence:
                raise ValueError("stored signer fence disagrees with signer publications")
            return {"scope": scope.hex(), "publication_id": publication_id, "signed_sequence": sequence}

    def fence(self, policy_value, context, owner_hash160, authorization, *, publication_id, agent_key):
        """Persist a barrier against this publication in this signer database.

        The caller must authenticate and authorize access to this local API and
        independently approve the supplied context. This operation does not
        require the old snapshot to remain within its UTC validity window. It
        cannot revoke signatures already produced or delivered.
        """
        _, _, scope, operation = _identity(policy_value, context, owner_hash160, authorization,
                                            publication_id, agent_key)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            fenced = db.execute("SELECT signed_sequence FROM signed_zone_fences WHERE scope = ? AND publication_id = ?",
                                (scope, operation)).fetchone()
            if fenced is None:
                signed = db.execute("SELECT sequence FROM signed_zone_publications WHERE scope = ? AND publication_id = ?",
                                    (scope, operation)).fetchone()
                sequence = signed[0] if signed is not None else None
                db.execute("INSERT INTO signed_zone_fences(scope, publication_id, signed_sequence) VALUES (?, ?, ?)",
                           (scope, operation, sequence))
            else:
                sequence = fenced[0]
        return {"scope": scope.hex(), "publication_id": publication_id, "signed_sequence": sequence}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--init", required=True, type=Path, help="initialize a new signer database")
    args = parser.parse_args()
    try:
        SnapshotSigner.create(args.init)
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.exit(2, f"signer state: {error}\n")


if __name__ == "__main__":
    main()
