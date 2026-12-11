"""Independently replay a completed run's public transaction trace with chain-gang."""

import argparse
from collections import Counter
import gzip
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, validate_spend
from fourthgraph.bsv.transaction import Transaction

from mesh import SEATS, encode, require


HERE = Path(__file__).resolve().parent


def read_json(path):
    return json.loads(path.read_bytes())


def verify_observers(workspace, summary):
    dirs = [workspace / f"seat-{seat}" for seat in range(SEATS)]
    roster = [read_json(workspace / f"invitations/{seat}.json") for seat in range(SEATS)]
    require(len({item["identity"] for item in roster}) == SEATS, "seats did not use distinct identities")
    anchor = (dirs[0] / "public-transcript.json").read_bytes()
    transcript = json.loads(anchor)
    terms = transcript["invitation"].copy()
    table = terms.pop("table")
    require(terms["player_count"] == SEATS and terms["seat_order"] == list(range(SEATS)) and
            [item["identity_key"] for item in terms["roster"]] == [item["identity"] for item in roster] and
            sha256(encode({"terms": terms, "invites": roster})).hexdigest() == table, "table commitment differs")
    require(len(transcript["registrations"]) == SEATS and
            [item["shuffler"] for item in transcript["shuffles"]] == list(range(SEATS)), "incomplete public transcript")
    waits = {street: [] for street in (1, 2, 3, 4)}
    results = []
    for seat, directory in enumerate(dirs):
        require((directory / "public-transcript.json").read_bytes() == anchor, "public transcript differs by seat")
        result = read_json(directory / "result.json")
        results.append(result)
        logs = [json.loads(line) for line in (workspace / f"seat-{seat}.jsonl").read_bytes().splitlines()]
        require(logs[0]["table"] == table and logs[0]["peer_count"] == 5 and logs[0]["tls"] == "1.3", "incomplete mesh")
        require([item["shuffler"] for item in logs if item["event"] == "shuffle_verified"] == list(range(SEATS)),
                "a player did not verify every shuffle")
        require([item["count"] for item in logs if item["event"] == "keys_verified"] == [SEATS],
                "a player did not verify every registration")
        dealt, = [item for item in logs if item["event"] == "private_deal_verified"]
        require(set(dealt) == {"event", "outpoint", "verified_hole_cards", "received_private_shares"} and
                dealt["verified_hole_cards"] == 2 and dealt["received_private_shares"] == 10, "invalid private-deal receipt")
        opened = [item for item in logs if item["event"] == "public_shares_received"]
        require([(item["street"], item["shares"]) for item in opened] == [(1, 18), (2, 6), (3, 6), (4, 72)],
                "incorrect public opening batches")
        for item in opened:
            waits[item["street"]].append(item["wait_ms"])
        require(logs[-1] == {"event": "settlement_verified", **result}, "terminal log differs from result")
    require(all(result == results[0] for result in results), "players disagree on the verified settlement")
    require(results[0] == {key: summary[key] for key in results[0]} and
            len(set(summary["player_pids"])) == SEATS and summary["players_agreed"] == SEATS, "runner result differs")
    waits = {street: {"min": min(samples), "median": median(samples), "max": max(samples)} for street, samples in waits.items()}
    return transcript, sha256(anchor).hexdigest(), waits


def verify_transactions(workspace, fixture, summary, transcript):
    def chain(seat):
        with gzip.open(workspace / f"seat-{seat}/public-chain.json.gz", "rt") as file:
            return json.load(file)

    trace = chain(0)
    require(all(chain(seat) == trace for seat in range(1, SEATS)), "players selected different chain events")
    history = trace["transactions"]
    txs = {txid: Transaction.parse(bytes.fromhex(raw)) for txid, raw in history.items()}
    require(all(tx.txid() == txid for txid, tx in txs.items()), "incorrect transaction archive index")
    source = Transaction.parse(bytes.fromhex(fixture["funding_source"]))
    require(txs[source.txid()] == source, "wrong public funding source")
    events = trace["events"]
    require(events[0]["receipt"]["parent_txids"] == [source.txid()], "Fund spends a different funding grant")
    spends = set()
    heights = {}
    for height, event in enumerate(events, fixture["source_height"] + 1):
        receipt = event["receipt"]
        tx = txs[receipt["txid"]]
        inputs = {(item.txid, item.vout) for item in tx.inputs}
        require(not spends.intersection(inputs), "public trace reuses a spent input")
        spends.update(inputs)
        parents = [history[txid] for txid in receipt["parent_txids"]]
        utxo_heights = [heights.get(item.txid, fixture["source_height"]) for item in tx.inputs]
        checked = validate_spend({"schema": REQUEST_SCHEMA, "transaction_hex": tx.serialize().hex(), "parents": parents,
                                  "utxo_heights": utxo_heights, "spend_height": height,
                                  "activation_height": fixture["activation_height"]})
        require(checked["status"] == "accepted" and json.loads(encode(checked)) == receipt,
                f"independent chain-gang replay differs at {event['label']}")
        heights[tx.txid_wire()] = height
    settled = txs[summary["settlement"]]
    require(events[-1]["label"] == "settle" and events[-1]["receipt"]["txid"] == settled.txid() and
            f"{settled.inputs[0].txid[::-1].hex()}:{settled.inputs[0].vout}" == summary["game_outpoint"], "wrong terminal spend")
    payment_outputs = [{"sats": out.value, "script": out.script.hex()} for out in settled.outputs[:-1]]
    require(payment_outputs == summary["payments"] and sum(item["sats"] for item in payment_outputs) == 1_560_000 and
            {item["script"] for item in payment_outputs} == {item["payout_script"] for item in transcript["invitation"]["roster"]},
            "wrong funded recipients or amounts")
    require(len(events) == summary["verified_spends"], "incorrect spend count")
    return Counter(event["label"] for event in events), events[-1]["receipt"]["engine"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--fixture", type=Path, default=HERE / "fixtures/chain.json")
    args = parser.parse_args()
    work = args.workspace
    summary = read_json(work / "summary.json")
    transcript, transcript_hash, waits = verify_observers(work, summary)
    counts, engine = verify_transactions(work, read_json(args.fixture), summary, transcript)
    result = {**summary, "hand_id": transcript["hand_id"], "deck": transcript["deck"],
              "transcript_sha256": transcript_hash, "public_share_wait_ms": waits,
              "independent_chain_gang": engine, "spend_counts": dict(counts)}
    (work / "verified.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
