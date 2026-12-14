"""One synthetic reserve cycle. The SDK fixture has no external side effects."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from fixture_host import create_host

CASE = json.loads(Path(__file__).with_name("cctp-case.json").read_text())
DEPOSIT = {"ref": "test:deposit:1", "recipient": "local:holder", "units": "100", "final": True}
RELEASE = {"ref": "test:release:1", "destination": "test:reserve-holder", "units": "40",
           "burn_txid": CASE["change_output"]["outpoint"].split(":")[0]}
STEPS = ("deposit", "issue", "burn", "release")


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)


def settle(host, operation):
    def call(method, **payload):
        response = host.call(dict(version="foundry.app/1", profile=CASE["profile"],
                                  method=method, input=payload))
        if not response["ok"]:
            raise ValueError(response["error"])
        return response["result"]

    issue = operation == "issue"
    intent = CASE[operation + "_intent"]
    prepared = call("prepare", operation=operation, intent=intent)
    result = call("assemble", prepared=prepared, approvals=CASE["approvals"])
    raw = result["transaction"]
    output = CASE["issued_output" if issue else "change_output"]
    units = "100" if issue else "60"
    expected = dict(minted_units="100" if issue else "0", burned_units="0" if issue else "40",
                    consumed_outpoints=[] if issue else [CASE["issued_output"]["outpoint"]],
                    outputs=[dict(output, units=units)])
    if raw != CASE[operation + "_transaction"] or result["effects"] != expected:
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


def reconcile(db):
    reserve = dict(db.execute("SELECT step, delta FROM reserve"))
    token = dict(db.execute("SELECT step, delta FROM token"))
    events = reserve | token
    n = len(events)
    if (set(events) != set(STEPS[:n]) or
            events != dict(zip(STEPS[:n], (100, 100, -40, -40)))):
        raise ValueError("inconsistent cycle")
    held, supply = sum(reserve.values()), sum(token.values())
    return dict(state=("empty", "pending_issue", "issued", "pending_release", "complete")[n],
                reserve=held, outstanding=supply, pending=held - supply,
                releases=int("release" in reserve), issues=int("issue" in token))


def advance(path, through, deposit, release):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        for ledger in ("reserve", "token"):
            db.execute(f"""CREATE TABLE IF NOT EXISTS {ledger}
                       (step TEXT PRIMARY KEY, ref TEXT UNIQUE, delta INTEGER, payload TEXT)""")
        reconcile(db)
        for step in STEPS[:STEPS.index(through) + 1]:
            if step in ("deposit", "release"):
                payload, approved, delta = ((deposit, DEPOSIT, 100) if step == "deposit"
                                            else (release, RELEASE, -40))
                row = db.execute("SELECT payload FROM reserve WHERE ref=?", (payload["ref"],)).fetchone()
                if row and row[0] != canonical(payload):
                    raise ValueError("reference conflict")
                if canonical(payload) != canonical(approved):
                    raise ValueError("unapproved synthetic credential or release")
                if not row:
                    db.execute("INSERT INTO reserve VALUES (?,?,?,?)",
                               (step, payload["ref"], delta, canonical(payload)))
            elif not db.execute("SELECT 1 FROM token WHERE step=?", (step,)).fetchone():
                record = settle(create_host(), step)
                if step == "burn":
                    issued = db.execute("SELECT payload FROM token WHERE step='issue'").fetchone()
                    if json.loads(issued[0])["effects"]["outputs"][0]["outpoint"] != (
                            record["effects"]["consumed_outpoints"][0]):
                        raise ValueError("wrong issued output")
                db.execute("INSERT INTO token VALUES (?,?,?,?)",
                           (step, deposit["ref"] if step == "issue" else RELEASE["burn_txid"],
                            100 if step == "issue" else -40, canonical(record)))
        return reconcile(db)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database")
    parser.add_argument("through", choices=STEPS)
    parser.add_argument("--deposit", type=json.loads, default=DEPOSIT)
    parser.add_argument("--release", type=json.loads, default=RELEASE)
    args = parser.parse_args()
    print(json.dumps(advance(args.database, args.through, args.deposit, args.release)))
