"""Durable, offline orchestration of immutable signed Zone publications.

Authority, signer and transport are caller-supplied. This module never selects a
chain view, supplies a key, or decides that a receipt is authentic.
"""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3

MAX_INTENT_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_BYTES = MAX_INTENT_BYTES + 8192
MAX_LIST_PAGE = 50
MAX_LIST_READ_BYTES = 4 * 1024 * 1024
MAX_PENDING_PAGE = 50
_LIST_ITEM_OVERHEAD = 8192 + 32 * (256 + 128 + 4096)
MAX_PENDING_VERIFY_BYTES = MAX_INTENT_BYTES + 2 * MAX_ARCHIVE_BYTES + _LIST_ITEM_OVERHEAD + 4096
_LIST_METADATA_ONLY_BYTES = 512
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_PUBLICATION = re.compile(r"[0-9a-f]{32}\Z")
_FIELDS = {"authorization", "records", "zone_root", "not_before", "not_after", "ttl",
           "context", "policy_value", "owner_hash160"}
_BASELINE_FIELDS = {"scope", "domain", "target", "height", "sequence", "snapshot_digest",
                    "object_digest", "size", "source"}
_SCHEMA = """
CREATE TABLE publications (
  scope TEXT NOT NULL, publication_id TEXT NOT NULL,
  intent BLOB NOT NULL, intent_digest TEXT NOT NULL,
  archive BLOB, archive_digest TEXT, archive_size INTEGER,
  state TEXT NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','signing','canceling','abandoned','ready')),
  fence_receipt BLOB,
  PRIMARY KEY(scope, publication_id),
  CHECK((archive IS NULL AND archive_digest IS NULL AND archive_size IS NULL) OR
        (archive IS NOT NULL AND archive_digest IS NOT NULL AND archive_size = length(archive))),
  CHECK((state = 'ready') = (archive IS NOT NULL)),
  CHECK((state = 'abandoned') = (fence_receipt IS NOT NULL))
) WITHOUT ROWID;
CREATE TABLE deliveries (
  scope TEXT NOT NULL, publication_id TEXT NOT NULL, destination TEXT NOT NULL,
  delivered INTEGER NOT NULL DEFAULT 0 CHECK(delivered IN (0, 1)),
  PRIMARY KEY(scope, publication_id, destination),
  FOREIGN KEY(scope, publication_id) REFERENCES publications(scope, publication_id)
) WITHOUT ROWID;
CREATE TABLE supersession_objects (
  digest TEXT PRIMARY KEY, size INTEGER NOT NULL, payload BLOB NOT NULL,
  CHECK(size = length(payload))
) WITHOUT ROWID;
CREATE TABLE supersession_observations (
  scope TEXT NOT NULL, publication_id TEXT NOT NULL, destination TEXT NOT NULL,
  original_digest TEXT NOT NULL, original_sequence INTEGER NOT NULL,
  object_digest TEXT NOT NULL REFERENCES supersession_objects(digest),
  target TEXT NOT NULL, height INTEGER NOT NULL, newer_sequence INTEGER NOT NULL,
  newer_snapshot_digest TEXT NOT NULL,
  observation BLOB NOT NULL, observation_digest TEXT NOT NULL,
  PRIMARY KEY(scope, publication_id, destination),
  FOREIGN KEY(scope, publication_id, destination) REFERENCES deliveries(scope, publication_id, destination)
) WITHOUT ROWID;
"""


def _canonical(value, maximum):
    def validate(item):
        if item is None or type(item) in (str, int, bool):
            return
        if type(item) is list:
            for entry in item:
                validate(entry)
            return
        if type(item) is dict and all(type(key) is str for key in item):
            for entry in item.values():
                validate(entry)
            return
        raise ValueError("expected JSON objects with string keys and integer values")

    try:
        validate(value)
        raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                         allow_nan=False).encode("ascii")
    except (TypeError, ValueError, RecursionError) as error:
        raise ValueError("invalid JSON value") from error
    if not 0 < len(raw) <= maximum:
        raise ValueError("canonical data size exceeded")
    return raw


def _require(callback, *args):
    if callback(*args) is not True:
        raise ValueError("callback did not approve")


class _PendingBudgetExceeded(ValueError):
    pass


def _archive_head(raw):
    """Bind callback-reported sequence and digest to the exact archive body."""
    try:
        archive = json.loads(raw)
        if type(archive) is not dict or set(archive) != {'authorization', 'snapshot', 'records'}:
            raise ValueError('invalid signed archive')
        body = archive['snapshot']['body']
        if type(body) is not dict or type(body.get('sequence')) is not int or body['sequence'] < 1:
            raise ValueError('invalid signed snapshot sequence')
        digest = sha256(b'YNS/signed-zone/v1/snapshot\x00' + _canonical(body, 8192)).hexdigest()
        return body['sequence'], digest
    except (KeyError, TypeError, RecursionError) as error:
        raise ValueError('invalid signed archive') from error


def _identity(scope, publication_id):
    if type(scope) is not str or _HASH.fullmatch(scope) is None:
        raise ValueError("scope must be 32-byte lowercase hex")
    if type(publication_id) is not str or _PUBLICATION.fullmatch(publication_id) is None:
        raise ValueError("publication_id must be 16-byte lowercase hex")


def _destinations(values):
    if type(values) not in (list, tuple) or not values or len(values) > 32:
        raise ValueError("one to 32 destinations required")
    if any(type(value) is not str or not 1 <= len(value.encode("utf-8")) <= 256 for value in values):
        raise ValueError("invalid destination")
    if len(set(values)) != len(values):
        raise ValueError("duplicate destination")
    return tuple(sorted(values))


def _baseline(scope, value, destinations):
    """Validate a bounded reference without treating it as authenticated."""
    if type(value) is not dict or set(value) != _BASELINE_FIELDS:
        raise ValueError("expected a complete baseline reference")
    if value["scope"] != scope or any(type(value[key]) is not str or _HASH.fullmatch(value[key]) is None
                                       for key in ("scope", "target", "snapshot_digest", "object_digest")):
        raise ValueError("invalid baseline hashes or scope")
    if (type(value["domain"]) is not str or not 1 <= len(value["domain"].encode("utf-8")) <= 255
            or value["source"] not in destinations):
        raise ValueError("invalid baseline domain or source")
    if (type(value["height"]) is not int or not 0 <= value["height"] <= 2**53 - 1
            or type(value["sequence"]) is not int or not 1 <= value["sequence"] <= 2**53 - 1
            or type(value["size"]) is not int or not 1 <= value["size"] <= MAX_ARCHIVE_BYTES):
        raise ValueError("invalid baseline height, sequence or size")
    return json.loads(_canonical(value, 4096))


class ZoneOutbox:
    """Two-phase local outbox; signer state may live in a different database.

    Callbacks must authenticate the scope, current control, time and policy. In
    particular, a transport response is not automatically a trusted receipt.
    """
    def __init__(self, path):
        if os.fspath(path) in ("", ":memory:"):
            raise ValueError("durable outbox path required")
        self.path = Path(path).absolute()

    @classmethod
    def create(cls, path):
        instance = cls(path)
        os.close(os.open(instance.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        with closing(instance._connect()) as db:
            db.executescript(_SCHEMA)
        return instance

    def _connect(self):
        if not self.path.is_file():
            raise FileNotFoundError(f"outbox unavailable: {self.path}")
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=10)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
        except BaseException:
            db.close()
            raise
        return db

    def enqueue(self, scope, publication_id, intent, destinations, *, authorize, baseline=None):
        """Commit exact approved intent before calling any signer.

        authorize(scope, intent) must reject stale or unapproved authority. The
        intent contains no private key and must be safe to persist in plaintext.
        If supplied, baseline is stored as part of the immutable intent in the
        same transaction. The caller must authenticate it and enforce it when
        signing and importing; storing it alone does not prove currentness.
        """
        _identity(scope, publication_id)
        if type(intent) is not dict or set(intent) != _FIELDS or type(intent["records"]) is not list:
            raise ValueError("expected complete publication intent")
        destinations = _destinations(destinations)
        intent = dict(intent)
        if baseline is not None:
            intent["baseline"] = _baseline(scope, baseline, destinations)
        raw = _canonical(intent, MAX_INTENT_BYTES)
        immutable = json.loads(raw)
        _require(authorize, scope, immutable)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT intent,state FROM publications WHERE scope=? AND publication_id=?",
                                  (scope, publication_id)).fetchone()
            if existing is None:
                blocked = db.execute("SELECT 1 FROM publications WHERE scope=? AND state IN ('queued','signing','canceling') LIMIT 1",
                                     (scope,)).fetchone()
                if blocked is not None:
                    raise ValueError("a prior publication in this scope is still awaiting signature")
                db.execute("INSERT INTO publications(scope,publication_id,intent,intent_digest) VALUES(?,?,?,?)",
                           (scope, publication_id, raw, sha256(raw).hexdigest()))
                db.executemany("INSERT INTO deliveries(scope,publication_id,destination) VALUES(?,?,?)",
                               ((scope, publication_id, destination) for destination in destinations))
            else:
                if existing[1] in ('canceling', 'abandoned'):
                    raise ValueError("publication ID is canceling or abandoned")
                rows = db.execute("SELECT destination FROM deliveries WHERE scope=? AND publication_id=? ORDER BY destination",
                                  (scope, publication_id)).fetchall()
                if existing[0] != raw or tuple(row[0] for row in rows) != destinations:
                    raise ValueError("publication ID already identifies a different intent or destination set")

    @staticmethod
    def _load_from_db(db, scope, publication_id):
        _identity(scope, publication_id)
        bounds = db.execute("SELECT length(intent),typeof(intent),length(archive),typeof(archive),"
                            "length(CAST(intent_digest AS BLOB)),typeof(intent_digest),"
                            "length(CAST(archive_digest AS BLOB)),typeof(archive_digest),typeof(archive_size) "
                            "FROM publications WHERE scope=? AND publication_id=?", (scope, publication_id)).fetchone()
        if bounds is None:
            raise KeyError("unknown publication")
        intent_len, intent_type, archive_len, archive_type, digest_len, digest_type, alen, atype, stype = bounds
        if (intent_type != 'blob' or type(intent_len) is not int or not 0 < intent_len <= MAX_INTENT_BYTES
                or digest_type != 'text' or digest_len != 64):
            raise ValueError("stored intent is corrupt")
        if not ((archive_type == 'null' and atype == 'null' and stype == 'null')
                or (archive_type == 'blob' and type(archive_len) is int and 0 < archive_len <= MAX_ARCHIVE_BYTES
                    and atype == 'text' and alen == 64 and stype == 'integer')):
            raise ValueError("stored archive is corrupt")
        row = db.execute("SELECT intent,intent_digest,archive,archive_digest,archive_size FROM publications "
                         "WHERE scope=? AND publication_id=?", (scope, publication_id)).fetchone()
        intent, digest, archive, archive_digest, size = row
        if (type(intent) is not bytes or not 0 < len(intent) <= MAX_INTENT_BYTES
                or type(digest) is not str or _HASH.fullmatch(digest) is None
                or sha256(intent).hexdigest() != digest or _canonical(json.loads(intent), MAX_INTENT_BYTES) != intent):
            raise ValueError("stored intent is corrupt")
        if archive is not None and (type(archive) is not bytes or not 0 < len(archive) <= MAX_ARCHIVE_BYTES
                                    or type(size) is not int
                                    or type(archive_digest) is not str or _HASH.fullmatch(archive_digest) is None
                                    or len(archive) != size or sha256(archive).hexdigest() != archive_digest
                                    or _canonical(json.loads(archive), MAX_ARCHIVE_BYTES) != archive):
            raise ValueError("stored archive is corrupt")
        if archive is None and (archive_digest is not None or size is not None):
            raise ValueError("stored archive metadata is corrupt")
        return json.loads(intent), archive

    def _load(self, scope, publication_id):
        _identity(scope, publication_id)
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            return self._load_from_db(db, scope, publication_id)

    def read_intent(self, scope, publication_id):
        """Return the exact committed intent, including any stored baseline."""
        intent, _ = self._load(scope, publication_id)
        return intent

    @staticmethod
    def _require_recovery_schema(db):
        # An empty old database must not look like a healthy empty inventory.
        db.execute("SELECT scope,publication_id,intent,intent_digest,archive,archive_digest,archive_size,"
                   "state,fence_receipt FROM publications LIMIT 0")
        db.execute("SELECT scope,publication_id,destination,delivered FROM deliveries LIMIT 0")
        db.execute("SELECT digest,size,payload FROM supersession_objects LIMIT 0")
        db.execute("SELECT scope,publication_id,destination,original_digest,original_sequence,object_digest,"
                   "target,height,newer_sequence,newer_snapshot_digest,observation,observation_digest "
                   "FROM supersession_observations LIMIT 0")

    @classmethod
    def _operation_from_db(cls, db, scope, publication_id, *, loaded=None):
        """Read one operation and its checked durable metadata in one snapshot."""
        intent, archive = cls._load_from_db(db, scope, publication_id) if loaded is None else loaded
        row = db.execute("SELECT CASE WHEN typeof(state)='text' AND state IN "
                         "('queued','signing','canceling','abandoned','ready') THEN state ELSE NULL END,"
                         "CASE WHEN typeof(fence_receipt)='blob' AND length(fence_receipt)<=4096 "
                         "THEN fence_receipt ELSE NULL END,length(fence_receipt),typeof(fence_receipt) "
                         "FROM publications WHERE scope=? AND publication_id=?", (scope, publication_id)).fetchone()
        if row is None:
            raise KeyError("unknown publication")
        state, fence, fence_size, fence_type = row
        if fence_type != 'null' and (fence_type != 'blob' or fence_size is None or not 0 < fence_size <= 4096):
            raise ValueError("stored fence receipt is corrupt")
        if state not in ('queued', 'signing', 'canceling', 'abandoned', 'ready'):
            raise ValueError("stored publication state is corrupt")
        if (state == 'ready') != (archive is not None) or (state == 'abandoned') != (fence is not None):
            raise ValueError("stored publication state disagrees with its evidence")
        if fence is not None:
            if type(fence) is not bytes or not 0 < len(fence) <= 4096:
                raise ValueError("stored fence receipt is corrupt")
            receipt = json.loads(fence)
            if (_canonical(receipt, 4096) != fence or type(receipt) is not dict
                    or set(receipt) != {'scope', 'publication_id', 'signed_sequence'}
                    or receipt['scope'] != scope or receipt['publication_id'] != publication_id
                    or (receipt['signed_sequence'] is not None and
                        (type(receipt['signed_sequence']) is not int or
                         not 1 <= receipt['signed_sequence'] <= 2**53 - 1))):
                raise ValueError("stored fence receipt is corrupt")
        rows = db.execute("SELECT CASE WHEN typeof(destination)='text' "
                          "AND length(CAST(destination AS BLOB)) BETWEEN 1 AND 256 THEN destination ELSE NULL END, "
                          "CASE WHEN typeof(delivered)='integer' AND delivered IN (0,1) THEN delivered ELSE NULL END "
                          "FROM deliveries WHERE scope=? AND publication_id=? ORDER BY destination LIMIT 33",
                          (scope, publication_id)).fetchall()
        names = [name for name, _ in rows]
        _destinations(names)
        if any(type(delivered) is not int or delivered not in (0, 1) or (delivered and state != 'ready')
               for _, delivered in rows):
            raise ValueError("stored delivery state is corrupt")
        if (type(intent) is not dict or set(intent) not in (_FIELDS, _FIELDS | {'baseline'})
                or type(intent.get('records')) is not list):
            raise ValueError("stored publication intent has invalid fields")
        if 'baseline' in intent:
            _baseline(scope, intent['baseline'], names)
        destinations = []
        for name, delivered in rows:
            item = {'destination': name, 'delivered': bool(delivered)}
            observation = db.execute(
                "SELECT CASE WHEN typeof(target)='text' AND length(target)=64 THEN target ELSE NULL END,"
                "height,newer_sequence,"
                "CASE WHEN typeof(newer_snapshot_digest)='text' AND length(newer_snapshot_digest)=64 "
                "THEN newer_snapshot_digest ELSE NULL END,"
                "CASE WHEN typeof(object_digest)='text' AND length(object_digest)=64 THEN object_digest ELSE NULL END,"
                "original_sequence,"
                "CASE WHEN typeof(original_digest)='text' AND length(original_digest)=64 THEN original_digest ELSE NULL END,"
                "CASE WHEN typeof(observation)='blob' AND length(observation)<=4096 "
                "THEN observation ELSE NULL END,length(observation),typeof(observation),"
                "CASE WHEN typeof(observation_digest)='text' AND length(observation_digest)=64 "
                "THEN observation_digest ELSE NULL END "
                "FROM supersession_observations WHERE scope=? AND publication_id=? AND destination=?",
                (scope, publication_id, name)).fetchone()
            if observation is not None:
                (target, height, sequence, snapshot_digest, object_digest, original_sequence,
                 original_digest, encoded, observation_size, observation_type, observation_digest) = observation
                if (state != 'ready' or any(type(v) is not str or _HASH.fullmatch(v) is None
                                            for v in (target, snapshot_digest, object_digest, original_digest))
                        or type(height) is not int or not 0 <= height <= 2**53 - 1
                        or type(sequence) is not int or type(original_sequence) is not int
                        or not 1 <= original_sequence < sequence <= 2**53 - 1
                        or observation_type != 'blob' or type(observation_size) is not int
                        or not 0 < observation_size <= 4096 or type(encoded) is not bytes
                        or type(observation_digest) is not str or _HASH.fullmatch(observation_digest) is None
                        or sha256(encoded).hexdigest() != observation_digest
                        or sha256(archive).hexdigest() != original_digest
                        or _archive_head(archive)[0] != original_sequence):
                    raise ValueError('stored supersession metadata is corrupt')
                value = json.loads(encoded)
                if (type(value) is not dict or set(value) != {'destination', 'reference', 'time_low', 'time_high', 'receipt'}
                        or _canonical(value, 4096) != encoded or value['destination'] != name
                        or type(value['reference']) is not dict
                        or value['reference'].get('schema') != 'yns.signed-zone-ref/1'
                        or type(value['time_low']) is not int or type(value['time_high']) is not int
                        or not 0 <= value['time_low'] <= value['time_high'] <= 2**53 - 1):
                    raise ValueError('stored supersession observation is corrupt')
                ref = _baseline(scope, {k: v for k, v in value['reference'].items() if k != 'schema'} |
                                {'source': name}, [name])
                baseline = intent.get('baseline')
                if (type(baseline) is not dict or baseline.get('source') != name
                        or any(ref[k] != baseline[k] for k in ('scope', 'domain', 'target', 'height'))
                        or (target, height, sequence, snapshot_digest, object_digest) !=
                           (ref['target'], ref['height'], ref['sequence'], ref['snapshot_digest'], ref['object_digest'])):
                    raise ValueError('stored supersession metadata differs from observation')
                item['supersession'] = {'status': 'historical_unverified', 'target': target, 'height': height,
                                        'sequence': sequence, 'snapshot_digest': snapshot_digest,
                                        'object_digest': object_digest, 'original_sequence': original_sequence}
            destinations.append(item)
        return {'scope': scope, 'publication_id': publication_id, 'state': state, 'prepared': archive is not None,
                'destinations': destinations}

    def operation(self, scope, publication_id):
        """Return validated historical local metadata for one publication."""
        _identity(scope, publication_id)
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            self._require_recovery_schema(db)
            return self._operation_from_db(db, scope, publication_id)

    def read_archive(self, scope, publication_id):
        """Return exact checked archive bytes, or None if not yet persisted."""
        _identity(scope, publication_id)
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            self._require_recovery_schema(db)
            _, archive = self._load_from_db(db, scope, publication_id)
            return archive

    def list_scope(self, scope, *, cursor=None, limit=20):
        """Page through one scope in ID order; delivery flags are historical.

        Each page is a single SQLite read snapshot. Later inserts before a
        cursor can be missed, so callers seeking a fresh inventory restart.
        An item larger than the page read budget is returned as unverified
        metadata only; use operation() for an explicit full inspection.
        """
        if type(scope) is not str or _HASH.fullmatch(scope) is None:
            raise ValueError("scope must be 32-byte lowercase hex")
        if cursor is not None:
            _identity(scope, cursor)
        if type(limit) is not int or not 1 <= limit <= MAX_LIST_PAGE:
            raise ValueError(f"limit must be an integer in 1..{MAX_LIST_PAGE}")
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            self._require_recovery_schema(db)
            rows = db.execute("SELECT CASE WHEN typeof(publication_id)='text' AND length(publication_id)=32 "
                              "THEN publication_id ELSE NULL END,length(intent),length(archive),"
                              "typeof(intent),typeof(archive) FROM publications "
                              "WHERE scope=? AND publication_id>? ORDER BY publication_id LIMIT ?",
                              (scope, cursor or '', limit + 1)).fetchall()
            for publication_id, _, _, _, _ in rows:
                _identity(scope, publication_id)
            items, consumed = [], 0
            for publication_id, intent_size, archive_size, intent_type, archive_type in rows[:limit]:
                if (intent_type != 'blob' or type(intent_size) is not int or not 0 < intent_size <= MAX_INTENT_BYTES
                        or archive_type not in ('null', 'blob')
                        or (archive_size is not None and (type(archive_size) is not int
                                                           or not 0 < archive_size <= MAX_ARCHIVE_BYTES))):
                    raise ValueError("stored publication size is corrupt")
                cost = intent_size + (archive_size or 0) + _LIST_ITEM_OVERHEAD
                if cost > MAX_LIST_READ_BYTES:
                    if consumed + _LIST_METADATA_ONLY_BYTES > MAX_LIST_READ_BYTES:
                        break
                    items.append({'scope': scope, 'publication_id': publication_id, 'metadata_only': True,
                                  'intent_size': intent_size, 'archive_size': archive_size})
                    consumed += _LIST_METADATA_ONLY_BYTES
                    continue
                if consumed + cost > MAX_LIST_READ_BYTES:
                    break
                items.append(self._operation_from_db(db, scope, publication_id))
                consumed += cost
            return {'items': items, 'next_cursor': items[-1]['publication_id'] if len(rows) > len(items) else None}

    def pending(self, *, cursor=None, limit=MAX_PENDING_PAGE):
        """Scan a bounded page of unacknowledged destinations.

        The caller must reauthenticate each item before preparing or sending.
        Cursor advances over scanned rows, including historical supersessions.
        Pages are independent snapshots; rescan to notice earlier insertions.
        """
        if type(limit) is not int or not 1 <= limit <= MAX_PENDING_PAGE:
            raise ValueError('invalid pending page limit')
        if cursor is None:
            after = ('', '', '')
        else:
            if type(cursor) is not dict or set(cursor) != {'scope', 'publication_id', 'destination'}:
                raise ValueError('invalid pending cursor')
            _identity(cursor['scope'], cursor['publication_id'])
            _destinations([cursor['destination']])
            after = (cursor['scope'], cursor['publication_id'], cursor['destination'])
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            self._require_recovery_schema(db)
            rows = db.execute(
                "SELECT CASE WHEN typeof(p.scope)='text' AND length(p.scope)=64 THEN p.scope ELSE NULL END,"
                "CASE WHEN typeof(p.publication_id)='text' AND length(p.publication_id)=32 THEN p.publication_id ELSE NULL END,"
                "CASE WHEN p.state IN ('queued','signing','canceling','abandoned','ready') THEN p.state ELSE NULL END,"
                "CASE WHEN typeof(d.destination)='text' AND length(CAST(d.destination AS BLOB)) BETWEEN 1 AND 256 "
                "THEN d.destination ELSE NULL END "
                "FROM publications p JOIN deliveries d USING(scope,publication_id) "
                "WHERE (p.scope,p.publication_id,d.destination)>(?,?,?) "
                "ORDER BY p.scope,p.publication_id,d.destination LIMIT ?", (*after, limit + 1)
            ).fetchall()
            result, cache, budget, scanned = [], {}, [MAX_PENDING_VERIFY_BYTES], []
            for scope, publication_id, state, destination in rows[:limit]:
                _identity(scope, publication_id)
                _destinations([destination])
                if state is None:
                    raise ValueError('stored pending state is corrupt')
                try:
                    sizes = db.execute('SELECT length(intent),length(archive) FROM publications '
                                       'WHERE scope=? AND publication_id=?', (scope, publication_id)).fetchone()
                    if (sizes is None or type(sizes[0]) is not int or not 0 < sizes[0] <= MAX_INTENT_BYTES
                            or (sizes[1] is not None and (type(sizes[1]) is not int
                                                          or not 0 < sizes[1] <= MAX_ARCHIVE_BYTES))):
                        raise ValueError('stored pending publication size is corrupt')
                    budget[0] -= sizes[0] + (sizes[1] or 0) + _LIST_ITEM_OVERHEAD
                    if budget[0] < 0:
                        raise _PendingBudgetExceeded('pending integrity scan byte budget exceeded')
                    loaded = self._load_from_db(db, scope, publication_id)
                    operation = self._operation_from_db(db, scope, publication_id, loaded=loaded)
                    target = next((item for item in operation['destinations'] if item['destination'] == destination), None)
                    if target is None:
                        raise ValueError('stored pending destination is corrupt')
                    observed = self._read_supersession_from_db(db, scope, publication_id, destination,
                                                               cache=cache, budget=budget, loaded=loaded)
                except _PendingBudgetExceeded:
                    if not scanned:
                        raise ValueError('single pending item exceeds integrity scan budget') from None
                    break
                scanned.append((scope, publication_id, state, destination))
                if operation['state'] != 'abandoned' and not target['delivered'] and observed is None:
                    result.append({"scope": scope, "publication_id": publication_id, "state": state,
                                   "prepared": state == 'ready', "destination": destination})
            next_cursor = None
            if len(rows) > len(scanned):
                scope, publication_id, _, destination = scanned[-1]
                next_cursor = {'scope': scope, 'publication_id': publication_id, 'destination': destination}
            return {'items': result, 'next_cursor': next_cursor}

    def observe_supersession(self, scope, publication_id, destination, newer_archive, observation,
                             *, verify_old, verify_new, authenticate_target):
        """Record a verified historical observation; callbacks run outside the write transaction.

        The verifier must authenticate both archives and the selected view/time;
        the target callback must authenticate that the exact destination served
        these bytes. Neither assertion proves future source behavior.
        """
        _identity(scope, publication_id)
        if type(destination) is not str:
            raise ValueError('invalid destination')
        if type(newer_archive) is not bytes or not 0 < len(newer_archive) <= MAX_ARCHIVE_BYTES:
            raise ValueError('expected a bounded newer archive')
        if (type(observation) is not dict or set(observation) !=
                {'destination', 'reference', 'time_low', 'time_high', 'receipt'}):
            raise ValueError('invalid supersession observation')
        encoded = _canonical(observation, 4096)
        observation = json.loads(encoded)
        if observation['destination'] != destination:
            raise ValueError('observation belongs to another destination')
        low, high = observation['time_low'], observation['time_high']
        if type(low) is not int or type(high) is not int or not 0 <= low <= high <= 2**53 - 1:
            raise ValueError('invalid observation UTC interval')
        reference = observation['reference']
        if type(reference) is not dict or reference.get('schema') != 'yns.signed-zone-ref/1':
            raise ValueError('expected a signed Zone archive reference')
        fields = {key: value for key, value in reference.items() if key != 'schema'}
        checked_ref = _baseline(scope, fields | {'source': destination}, [destination])
        if (checked_ref['object_digest'] != sha256(newer_archive).hexdigest()
                or checked_ref['size'] != len(newer_archive)):
            raise ValueError('newer archive differs from its reference')

        operation = self.operation(scope, publication_id)
        if operation['state'] != 'ready' or destination not in [row['destination'] for row in operation['destinations']]:
            raise ValueError('expected a prepared publication and its approved destination')
        intent, original = self._load(scope, publication_id)
        baseline = intent.get('baseline')
        if type(baseline) is not dict or baseline.get('source') != destination:
            raise ValueError('publication lacks the approved destination and view baseline')
        if any(checked_ref[key] != baseline[key] for key in ('scope', 'domain', 'target', 'height')):
            raise ValueError('newer archive belongs to another scope or view')
        old = verify_old(scope, json.loads(_canonical(intent, MAX_INTENT_BYTES)), original)
        new = verify_new(scope, json.loads(_canonical(intent, MAX_INTENT_BYTES)), newer_archive, json.loads(encoded))
        for verified in (old, new):
            if (type(verified) is not dict or verified.get('scope') != scope
                    or type(verified.get('sequence')) is not int or verified['sequence'] < 1
                    or type(verified.get('snapshot_digest')) is not str
                    or _HASH.fullmatch(verified['snapshot_digest']) is None):
                raise ValueError('archive verification did not return a valid signed head')
        if (new['sequence'], new['snapshot_digest']) != (checked_ref['sequence'], checked_ref['snapshot_digest']):
            raise ValueError('newer signed head differs from its reference')
        if (old['sequence'], old['snapshot_digest']) != _archive_head(original):
            raise ValueError('original signed head differs from its archive')
        if (new['sequence'], new['snapshot_digest']) != _archive_head(newer_archive):
            raise ValueError('newer signed head differs from its archive')
        if new['sequence'] <= old['sequence']:
            raise ValueError('newer archive must have a strictly greater sequence')
        old_sequence = old['sequence']
        _require(authenticate_target, destination, json.loads(encoded), newer_archive)
        original_digest, object_digest = sha256(original).hexdigest(), sha256(newer_archive).hexdigest()
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            current_intent, current_original = self._load_from_db(db, scope, publication_id)
            current = self._operation_from_db(db, scope, publication_id)
            if (current['state'] != 'ready' or current_intent != intent or current_original != original
                    or destination not in [row['destination'] for row in current['destinations']]):
                raise ValueError('publication changed during supersession verification')
            existing = self._read_supersession_from_db(db, scope, publication_id, destination)
            if existing is not None:
                if (existing['original_digest'], existing['original_sequence'], existing['object_digest']) != (
                        original_digest, old_sequence, object_digest):
                    raise ValueError('a different supersession observation is already recorded')
                if existing['observation'].get('reference') != reference or existing['archive'] != newer_archive:
                    raise ValueError('stored supersession observation is corrupt')
                return {'status': 'already_observed', 'object_digest': object_digest}
            db.execute('INSERT INTO supersession_objects(digest,size,payload) VALUES(?,?,?) '
                       'ON CONFLICT(digest) DO NOTHING', (object_digest, len(newer_archive), newer_archive))
            bounds = db.execute("SELECT typeof(payload),length(payload),"
                                "CASE WHEN typeof(size)='integer' THEN size ELSE NULL END "
                                "FROM supersession_objects WHERE digest=?", (object_digest,)).fetchone()
            if (bounds is None or bounds[0] != 'blob' or type(bounds[1]) is not int
                    or not 0 < bounds[1] <= MAX_ARCHIVE_BYTES or bounds[2] != bounds[1]
                    or bounds[1] != len(newer_archive)):
                raise ValueError('stored supersession object size or type is corrupt')
            stored = db.execute('SELECT payload FROM supersession_objects WHERE digest=?', (object_digest,)).fetchone()
            if stored is None or stored[0] != newer_archive:
                raise ValueError('stored supersession object differs from its digest')
            db.execute('INSERT INTO supersession_observations(scope,publication_id,destination,original_digest,'
                       'original_sequence,object_digest,target,height,newer_sequence,newer_snapshot_digest,observation,observation_digest) '
                       'VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                       (scope, publication_id, destination, original_digest, old_sequence, object_digest,
                        checked_ref['target'], checked_ref['height'], checked_ref['sequence'],
                        checked_ref['snapshot_digest'], encoded, sha256(encoded).hexdigest()))
        return {'status': 'observed', 'object_digest': object_digest}

    @classmethod
    def _read_supersession_from_db(cls, db, scope, publication_id, destination, *, cache=None, budget=None, loaded=None):
        row = db.execute("SELECT CASE WHEN typeof(original_digest)='text' AND length(original_digest)=64 "
                         "THEN original_digest ELSE NULL END,original_sequence,"
                         "CASE WHEN typeof(object_digest)='text' AND length(object_digest)=64 THEN object_digest ELSE NULL END,"
                         "CASE WHEN typeof(target)='text' AND length(target)=64 THEN target ELSE NULL END,height,newer_sequence,"
                         "CASE WHEN typeof(newer_snapshot_digest)='text' AND length(newer_snapshot_digest)=64 "
                         "THEN newer_snapshot_digest ELSE NULL END,"
                         "CASE WHEN typeof(observation)='blob' AND length(observation)<=4096 "
                         "THEN observation ELSE NULL END,length(observation),typeof(observation),"
                         "CASE WHEN typeof(observation_digest)='text' AND length(observation_digest)=64 "
                         "THEN observation_digest ELSE NULL END "
                         "FROM supersession_observations WHERE scope=? AND publication_id=? AND destination=?",
                         (scope, publication_id, destination)).fetchone()
        if row is None:
            return None
        original_digest, sequence, digest, target, height, new_sequence, new_digest, encoded, length, kind, observation_digest = row
        if (any(type(value) is not str or _HASH.fullmatch(value) is None
                for value in (original_digest, digest, target, new_digest))
                or type(sequence) is not int or type(new_sequence) is not int
                or not 1 <= sequence < new_sequence <= 2**53 - 1
                or type(height) is not int or not 0 <= height <= 2**53 - 1
                or kind != 'blob' or type(length) is not int or not 0 < length <= 4096 or type(encoded) is not bytes
                or type(observation_digest) is not str or _HASH.fullmatch(observation_digest) is None
                or sha256(encoded).hexdigest() != observation_digest):
            raise ValueError('stored supersession observation is corrupt')
        sizes = db.execute('SELECT length(intent),length(archive) FROM publications '
                           'WHERE scope=? AND publication_id=?', (scope, publication_id)).fetchone()
        if sizes is None or any(type(size) is not int or size <= 0 for size in sizes):
            raise ValueError('stored supersession publication is corrupt')
        if budget is not None:
            budget[0] -= length if loaded is not None else sum(sizes) + length
            if budget[0] < 0:
                raise _PendingBudgetExceeded('pending integrity scan byte budget exceeded')
        intent, original = cls._load_from_db(db, scope, publication_id) if loaded is None else loaded
        if (original is None or sha256(original).hexdigest() != original_digest
                or _archive_head(original)[0] != sequence or _canonical(json.loads(encoded), 4096) != encoded):
            raise ValueError('stored supersession evidence is corrupt')
        observed = json.loads(encoded)
        if (type(observed) is not dict or set(observed) != {'destination', 'reference', 'time_low', 'time_high', 'receipt'}
                or observed['destination'] != destination or type(observed['reference']) is not dict
                or observed['reference'].get('schema') != 'yns.signed-zone-ref/1'
                or type(observed['time_low']) is not int or type(observed['time_high']) is not int
                or not 0 <= observed['time_low'] <= observed['time_high'] <= 2**53 - 1):
            raise ValueError('stored supersession observation is corrupt')
        ref = _baseline(scope, {k: v for k, v in observed['reference'].items() if k != 'schema'} |
                        {'source': destination}, [destination])
        baseline = intent.get('baseline')
        if (type(baseline) is not dict or baseline.get('source') != destination
                or any(ref[k] != baseline[k] for k in ('scope', 'domain', 'target', 'height'))
                or ref['object_digest'] != digest or ref['sequence'] <= sequence
                or (target, height, new_sequence, new_digest) !=
                   (ref['target'], ref['height'], ref['sequence'], ref['snapshot_digest'])):
            raise ValueError('stored supersession evidence differs from its references')
        if cache is not None and digest in cache:
            size, head = cache[digest]
            raw = None
        else:
            size_row = db.execute('SELECT typeof(payload),length(payload),size FROM supersession_objects WHERE digest=?',
                                  (digest,)).fetchone()
            if (size_row is None or size_row[0] != 'blob' or type(size_row[1]) is not int or size_row[1] != size_row[2]
                    or not 0 < size_row[1] <= MAX_ARCHIVE_BYTES):
                raise ValueError('stored supersession object is missing or corrupt')
            size = size_row[1]
            if budget is not None:
                budget[0] -= size
                if budget[0] < 0:
                    raise _PendingBudgetExceeded('pending integrity scan byte budget exceeded')
            raw = db.execute('SELECT payload FROM supersession_objects WHERE digest=?', (digest,)).fetchone()[0]
            if type(raw) is not bytes or len(raw) != size or sha256(raw).hexdigest() != digest:
                raise ValueError('stored supersession object is corrupt')
            head = _archive_head(raw)
            if cache is not None:
                cache[digest] = (size, head)
        if (ref['size'], ref['sequence'], ref['snapshot_digest']) != (size, *head):
            raise ValueError('stored supersession evidence differs from its archive')
        return {'original_digest': original_digest, 'original_sequence': sequence, 'object_digest': digest,
                'observation': observed, 'archive': raw, 'verification': 'integrity_only'}

    def read_supersession(self, scope, publication_id, destination):
        """Read and hash-check evidence; caller must reverify its historical meaning."""
        _identity(scope, publication_id)
        _destinations([destination])
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            self._require_recovery_schema(db)
            self._operation_from_db(db, scope, publication_id)
            return self._read_supersession_from_db(db, scope, publication_id, destination)

    def status(self, scope, publication_id):
        _identity(scope, publication_id)
        with closing(self._connect()) as db:
            row = db.execute("SELECT state,fence_receipt FROM publications WHERE scope=? AND publication_id=?",
                             (scope, publication_id)).fetchone()
        if row is None:
            raise KeyError("unknown publication")
        return {"state": row[0], "fence_receipt": None if row[1] is None else json.loads(row[1])}

    def prepare(self, scope, publication_id, *, signer_contract, authorize, sign, verify):
        """Return a stored archive or safely resume signer preparation.

        sign(scope, publication_id, intent) must provide durable idempotency;
        verify(scope, intent, archive) verifies full signed data and authority.
        Callback errors leave the committed intent available for retry.
        """
        if (type(signer_contract) is not dict
                or set(signer_contract) != {"durable_idempotency", "exclusive_scope_writer"}
                or any(value is not True for value in signer_contract.values())):
            raise ValueError("signer must attest durable idempotency and exclusive scope writer")
        intent, archive = self._load(scope, publication_id)
        _require(authorize, scope, json.loads(_canonical(intent, MAX_INTENT_BYTES)))
        if archive is None:
            with closing(self._connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT state,archive FROM publications WHERE scope=? AND publication_id=?",
                                 (scope, publication_id)).fetchone()
                if row[0] == 'ready':
                    archive = row[1]
                elif row[0] not in ('queued', 'signing'):
                    raise ValueError("publication is not eligible for signing")
                else:
                    db.execute("UPDATE publications SET state='signing' WHERE scope=? AND publication_id=? AND state='queued'",
                               (scope, publication_id))
            if archive is not None:
                _, archive = self._load(scope, publication_id)
                _require(verify, scope, json.loads(_canonical(intent, MAX_INTENT_BYTES)), json.loads(archive))
                return archive
            snapshot = sign(scope, publication_id, json.loads(_canonical(intent, MAX_INTENT_BYTES)))
            value = {"authorization": intent["authorization"], "snapshot": snapshot, "records": intent["records"]}
            raw = _canonical(value, MAX_ARCHIVE_BYTES)
            _require(verify, scope, json.loads(_canonical(intent, MAX_INTENT_BYTES)), json.loads(raw))
            with closing(self._connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                state, old = db.execute("SELECT state,archive FROM publications WHERE scope=? AND publication_id=?",
                                        (scope, publication_id)).fetchone()
                if old is not None and old != raw:
                    raise ValueError("signer returned inconsistent archive for the same publication ID")
                if old is None:
                    if state != 'signing':
                        raise ValueError("publication canceled before archive commit")
                    db.execute("UPDATE publications SET archive=?,archive_digest=?,archive_size=?,state='ready' "
                               "WHERE scope=? AND publication_id=? AND state='signing'",
                               (raw, sha256(raw).hexdigest(), len(raw), scope, publication_id))
            archive = raw
        else:
            _require(verify, scope, json.loads(_canonical(intent, MAX_INTENT_BYTES)), json.loads(archive))
        return archive

    def cancel(self, scope, publication_id, *, authenticate, fence, verify_fence):
        """Fence signing and abandon an unsigned intent without authorizing a new signature.

        authenticate(scope, intent) authorizes this operation independently of
        record UTC. fence(scope, publication_id, intent) must persist a signer
        fence; verify_fence must authenticate that exact response and signer.
        A failed callback leaves the scope blocked in canceling for retry.
        """
        intent, archive = self._load(scope, publication_id)
        _require(authenticate, scope, json.loads(_canonical(intent, MAX_INTENT_BYTES)))
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            state, receipt = db.execute("SELECT state,fence_receipt FROM publications WHERE scope=? AND publication_id=?",
                                        (scope, publication_id)).fetchone()
            if state == 'ready':
                raise ValueError("cannot cancel a stored signed archive")
            if state == 'abandoned':
                return json.loads(receipt)
            db.execute("UPDATE publications SET state='canceling' WHERE scope=? AND publication_id=?",
                       (scope, publication_id))
        result = fence(scope, publication_id, json.loads(_canonical(intent, MAX_INTENT_BYTES)))
        if (type(result) is not dict or set(result) != {'scope', 'publication_id', 'signed_sequence'}
                or result['scope'] != scope or result['publication_id'] != publication_id
                or (result['signed_sequence'] is not None
                    and (type(result['signed_sequence']) is not int or result['signed_sequence'] < 1))):
            raise ValueError("invalid signer fence receipt")
        _require(verify_fence, scope, publication_id, json.loads(_canonical(intent, MAX_INTENT_BYTES)), dict(result))
        raw = _canonical(result, 4096)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            state, stored = db.execute("SELECT state,fence_receipt FROM publications WHERE scope=? AND publication_id=?",
                                       (scope, publication_id)).fetchone()
            if state == 'abandoned':
                if stored != raw:
                    raise ValueError("inconsistent signer fence receipt")
            elif state != 'canceling':
                raise ValueError("publication cancellation state changed")
            else:
                db.execute("UPDATE publications SET state='abandoned',fence_receipt=? WHERE scope=? AND publication_id=? AND state='canceling'",
                           (raw, scope, publication_id))
        return json.loads(raw)

    def deliver(self, scope, publication_id, destination, *, authorize, verify, send, verify_receipt):
        """Send exact saved bytes; acknowledgement needs independent verification.

        Delivery is at least once. Callbacks must use fresh authority and time;
        verify_receipt must authenticate the destination's exact receipt.
        """
        _identity(scope, publication_id)
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            self._require_recovery_schema(db)
            intent, archive = self._load_from_db(db, scope, publication_id)
            self._operation_from_db(db, scope, publication_id)
            if archive is None:
                raise ValueError("archive is not prepared")
            row = db.execute("SELECT delivered FROM deliveries WHERE scope=? AND publication_id=? AND destination=?",
                             (scope, publication_id, destination)).fetchone()
            observed = self._read_supersession_from_db(db, scope, publication_id, destination)
        if row is None:
            raise ValueError("destination was not approved for this publication")
        _require(authorize, scope, json.loads(_canonical(intent, MAX_INTENT_BYTES)))
        _require(verify, scope, json.loads(_canonical(intent, MAX_INTENT_BYTES)), json.loads(archive))
        if row[0]:
            return "delivered"
        if observed is not None:
            return "superseded"
        digest = sha256(archive).hexdigest()
        receipt = send(destination, archive)
        if type(receipt) is not dict or receipt.get("status") not in ("accepted", "duplicate"):
            raise ValueError("publication not accepted")
        reference = receipt.get("reference")
        if (type(reference) is not dict or type(reference.get("size")) is not int
                or (reference.get("object_digest"), reference["size"]) != (digest, len(archive))):
            raise ValueError("receipt does not bind exact archive bytes")
        _require(verify_receipt, destination, dict(receipt), digest, len(archive))
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE deliveries SET delivered=1 WHERE scope=? AND publication_id=? AND destination=?",
                       (scope, publication_id, destination))
        return "delivered"
