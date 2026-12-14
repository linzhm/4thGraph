"""One synthetic reserve cycle. The SDK fixture has no external side effects."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from dataclasses import asdict
from fourthgraph.bsv.transaction import Transaction
from fixture_host import create_host, SECOND, REMAINDER, PIN

CASE = json.loads(Path(__file__).with_name("cctp-case.json").read_text())
DEPOSIT = {"ref": "test:deposit:1", "recipient": "local:holder", "units": "100", "final": True}
RELEASE = {"ref": "test:release:1", "destination": "test:reserve-holder", "units": "40",
           "burn_txid": Transaction.parse(bytes.fromhex(CASE["burn_transaction"])).txid()}
SECOND_RELEASE = dict(RELEASE, ref="test:release:2", burn_txid=SECOND.txid())
STEPS = ("deposit", "issue", "burn", "release", "burn2", "release2")


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)


def settle(host, operation, second=False):
    def call(method, **payload):
        response = host.call(dict(version="foundry.app/1", profile=CASE["profile"],
                                  method=method, input=payload))
        if not response["ok"]:
            raise ValueError(response["error"])
        return response["result"]

    issue = operation == "issue"
    intent = CASE[operation + "_intent"]
    if second:
        intent = dict(inputs=[CASE["change_output"]], units="40")
    prepared = call("prepare", operation=operation, intent=intent)
    result = call("assemble", prepared=prepared, approvals=CASE["approvals"])
    raw = result["transaction"]
    output = CASE["issued_output" if issue else "change_output"]
    units = "100" if issue else "60"
    if second:
        output, units = asdict(REMAINDER), "20"
    expected = dict(minted_units="100" if issue else "0", burned_units="0" if issue else "40",
                    consumed_outpoints=[] if issue else [intent["inputs"][0]["outpoint"]],
                    outputs=[dict(output, units=units)])
    approved_raw = SECOND.serialize().hex() if second else CASE[operation + "_transaction"]
    if raw != approved_raw or result["effects"] != expected:
        raise ValueError("unexpected settlement")
    match = call("recognize", transaction=raw, vout=0)
    if match.get("status") != "Match" or match["original"].get("outpoint") != output["outpoint"]:
        raise ValueError(match)
    receipt = call("validate", operation="verify", output=output,
                   evidence=CASE["evidence"], expected_units=units)
    if receipt["units"] != units or receipt["output_sha256"] != output["output_sha256"] or (
            receipt["outpoint"] != output["outpoint"]):
        raise ValueError("receipt mismatch")
    record = dict(raw=raw, effects=expected, receipt=receipt)
    if not issue:
        plan = call("prepare_received_output", output=output)
        if plan["output"] != output or plan["kind"] != "prepare_receipt" or not plan["input_refs"]:
            raise ValueError("missing change plan")
        record["plan"] = plan
    return record


def event_id(record):
    # This pinned synthetic asset has one aggregate burn per transaction (ordinal 0).
    tx = Transaction.parse(bytes.fromhex(record["raw"]))
    return canonical(["local-fixture", PIN.protocol, PIN.profile_sha256, PIN.artifact_sha256,
                      tx.txid(), 0])


def release_once(db, step, payload):
    burn = "burn2" if step == "release2" else "burn"
    approved = SECOND_RELEASE if burn == "burn2" else RELEASE
    ref = payload["ref"]
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError("invalid reference")
    row = db.execute("SELECT payload FROM requests WHERE ref=?", (ref,)).fetchone()
    if row and row[0] != canonical(payload):
        raise ValueError("reference conflict")
    if canonical(payload) != canonical(dict(approved, ref=ref)):
        raise ValueError("unapproved synthetic credential or release")
    key, raw = db.execute("SELECT ref,payload FROM token WHERE step=?", (burn,)).fetchone()
    record = json.loads(raw)
    if (key != event_id(record) or json.loads(key)[-2] != payload["burn_txid"]
            or record["effects"]["burned_units"] != payload["units"]):
        raise ValueError("burn evidence mismatch")
    if not row:
        db.execute("INSERT INTO requests VALUES (?,?)", (ref, canonical(payload)))
    if not db.execute("SELECT 1 FROM reserve WHERE ref=?", (key,)).fetchone():
        db.execute("INSERT INTO reserve VALUES (?,?,?,?)", (step, key, -40, canonical(payload)))


def reconcile(db):
    reserve = dict(db.execute("SELECT step, delta FROM reserve"))
    token = dict(db.execute("SELECT step, delta FROM token"))
    events = reserve | token
    n = len(events)
    if (set(events) != set(STEPS[:n]) or
            events != dict(zip(STEPS[:n], (100, 100, -40, -40, -40, -40)))):
        raise ValueError("inconsistent cycle")
    held, supply = sum(reserve.values()), sum(token.values())
    return dict(state=("empty", "pending_issue", "issued", "pending_release", "complete", "pending_release", "complete")[n],
                reserve=held, outstanding=supply, pending=held - supply,
                releases=len(reserve) - int("deposit" in reserve), issues=int("issue" in token))


def advance(path, through, deposit, release):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        for ledger in ("reserve", "token"):
            db.execute(f"""CREATE TABLE IF NOT EXISTS {ledger}
                       (step TEXT PRIMARY KEY, ref TEXT UNIQUE, delta INTEGER, payload TEXT)""")
        if db.execute("PRAGMA user_version").fetchone()[0] != 1:
            if db.execute("SELECT 1 FROM token UNION ALL SELECT 1 FROM reserve").fetchone():
                raise ValueError("use a fresh fixture database for event-based releases")
            db.execute("PRAGMA user_version=1")
        db.execute("CREATE TABLE IF NOT EXISTS requests (ref TEXT PRIMARY KEY, payload TEXT)")
        reconcile(db)
        for step in STEPS[:STEPS.index(through) + 1]:
            if step == "deposit":
                if canonical(deposit) != canonical(DEPOSIT):
                    if db.execute("SELECT 1 FROM reserve WHERE ref=?", (deposit["ref"],)).fetchone():
                        raise ValueError("reference conflict")
                    raise ValueError("unapproved synthetic credential or release")
                db.execute("INSERT OR IGNORE INTO reserve VALUES (?,?,?,?)",
                           (step, deposit["ref"], 100, canonical(deposit)))
            elif step in ("release", "release2"):
                if step == through:
                    release_once(db, step, release)
                elif not db.execute("SELECT 1 FROM reserve WHERE step=?", (step,)).fetchone():
                    release_once(db, step, RELEASE)
            elif not db.execute("SELECT 1 FROM token WHERE step=?", (step,)).fetchone():
                second = step == "burn2"
                op = "burn" if second else step
                record = settle(create_host(second=second), op, second)
                key = deposit["ref"]
                if op == "burn":
                    previous = "burn" if second else "issue"
                    prior = db.execute("SELECT payload FROM token WHERE step=?", (previous,)).fetchone()
                    if json.loads(prior[0])["effects"]["outputs"][0]["outpoint"] != (
                            record["effects"]["consumed_outpoints"][0]):
                        raise ValueError("wrong burn input")
                    key = event_id(record)
                db.execute("INSERT INTO token VALUES (?,?,?,?)",
                           (step, key, 100 if op == "issue" else -40, canonical(record)))
        return reconcile(db)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database")
    parser.add_argument("through", choices=STEPS)
    parser.add_argument("--deposit", type=json.loads, default=DEPOSIT)
    parser.add_argument("--release", type=json.loads)
    args = parser.parse_args()
    if args.release is None:
        args.release = SECOND_RELEASE if args.through == "release2" else RELEASE
    print(json.dumps(advance(args.database, args.through, args.deposit, args.release)))
