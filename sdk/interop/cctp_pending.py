"""Local CCTP intake for trusted in-process replay results. No settlement backend."""

from contextlib import closing
import json
import sqlite3


def record(path, request_ref, report):
    """Only the configured replay runner supplies report. Never accept external JSON."""
    events = report["continuation"]["verified_effects"]
    changes = events["partial-burn"]["receipts"]
    if (len(changes) != 2 or [r["outpoint"] for r in changes] != events["full-burn"]["consumed_outpoints"]
            or any(r["provenance"] != "script-replay" for r in changes)):
        raise ValueError("expected checked continuation")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS pending_burn
                      (identity TEXT PRIMARY KEY, payload TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS intake_request
                      (ref TEXT PRIMARY KEY, identities TEXT NOT NULL)""")
        keys = []
        for name, event in sorted(events.items()):
            if report["historical_script_checks"][name]["txid"] != event["burn_txid"]:
                raise ValueError("different checked transaction")
            key = json.dumps([event[k] for k in ("network", "asset", "profile", "burn_txid", "burn_vout")])
            keys.append(key)
            payload = json.dumps(dict(event, state="pending_finality", provenance="script-replay",
                                      inclusion=None, finality=None), sort_keys=True)
            db.execute("INSERT OR IGNORE INTO pending_burn VALUES (?,?)", (key, payload))
            if db.execute("SELECT payload FROM pending_burn WHERE identity=?", (key,)).fetchone() != (payload,):
                raise ValueError("conflicting burn evidence")
        batch = json.dumps(keys)
        db.execute("INSERT OR IGNORE INTO intake_request VALUES (?,?)", (request_ref, batch))
        if db.execute("SELECT identities FROM intake_request WHERE ref=?", (request_ref,)).fetchone() != (batch,):
            raise ValueError("request reference conflict")
        return pending(db)


def pending(db):
    return [json.loads(row[0]) for row in db.execute("SELECT payload FROM pending_burn ORDER BY identity")]


def require_release(db, identity):
    if not db.execute("SELECT 1 FROM pending_burn WHERE identity=?", (identity,)).fetchone():
        raise ValueError("unknown burn")
    raise PermissionError("missing verified inclusion and policy finality")
