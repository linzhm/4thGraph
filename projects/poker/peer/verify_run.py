"""Independently replay a completed run's public transaction trace with chain-gang."""

import argparse
from collections import Counter, defaultdict
import gzip
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from struct import unpack_from

from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, validate_spend
from fourthgraph.bsv.transaction import Transaction

from funded import fixture_funding
from mesh import SEATS, _check_roster, _endpoint, _fingerprint, encode, require
from room import _terms as room_terms


HERE = Path(__file__).resolve().parent


def read_json(path):
    return json.loads(path.read_bytes())


def verify_room_receipts(workspaces, terms, invites):
    if "room_commitment" not in terms and "chain_backend" not in terms:
        return None
    require(terms.get("chain_backend") == "synthetic-chain-fixture" and "funding_source" in terms,
            "room handoff must commit to synthetic funding")
    seats = len(workspaces)
    _check_roster(invites, seats)
    roster = [{"seat": invite["seat"], "endpoint": "{}:{}".format(*_endpoint(invite)),
               "identity_key": invite["identity"], "certificate_sha256": _fingerprint(invite)} for invite in invites]
    receipt = read_json(workspaces[0] / "seat-0/room-ready.json")
    confirmed_terms = receipt["terms"]
    checkpoint = confirmed_terms["network"]["checkpoint"]
    expected_terms = room_terms(confirmed_terms["room_code"], seats, checkpoint["height"], checkpoint["hash"],
                                confirmed_terms["poker_contract"]["manifest_sha256"])
    require(encode(confirmed_terms) == encode(expected_terms) and
            all(confirmed_terms[key] == terms[key] for key in ("seat_order", "profile", "poker_contract")),
            "confirmed room terms differ from the game invitation")
    setup = {"terms": expected_terms, "roster": roster}
    commitment = sha256(encode(setup)).hexdigest()
    require(terms.get("room_commitment") == commitment, "room commitment differs from the game invitation")
    expected_receipt = encode({"status": "room_confirmed", "commitment": commitment, **setup})
    require(all(encode(read_json(workspace / f"seat-{seat}/room-ready.json")) == expected_receipt
                for seat, workspace in enumerate(workspaces)), "confirmed room receipts differ from the invited roster")
    return {"event": "room_confirmed", "commitment": commitment, "player_count": seats, "peer_count": seats - 1}


def verify_observers(workspaces, summary):
    seats = summary["players_agreed"]
    require(type(seats) is int and 2 <= seats <= SEATS, "invalid observed table size")
    expected = {f"{seat}.json" for seat in range(seats)}
    rosters = []
    for workspace in dict.fromkeys(workspaces):
        require({path.name for path in (workspace / "invitations").glob("*.json")} == expected,
                "missing or additional public invitation")
        rosters.append([read_json(workspace / f"invitations/{seat}.json") for seat in range(seats)])
    roster = rosters[0]
    require(all(items == roster for items in rosters), "local invitation copies differ")
    require(len({item["identity"] for item in roster}) == seats, "seats did not use distinct identities")
    anchor = (workspaces[0] / "seat-0/public-transcript.json").read_bytes()
    transcript = json.loads(anchor)
    terms = transcript["invitation"].copy()
    table = terms.pop("table")
    require(terms["player_count"] == seats and terms["seat_order"] == list(range(seats)) and
            [item["identity_key"] for item in terms["roster"]] == [item["identity"] for item in roster] and
            sha256(encode({"terms": terms, "invites": roster})).hexdigest() == table, "table commitment differs")
    room_confirmation = verify_room_receipts(workspaces, terms, roster)
    require(len(transcript["registrations"]) == seats and
            [item["shuffler"] for item in transcript["shuffles"]] == list(range(seats)), "incomplete public transcript")
    waits = {street: [] for street in (1, 2, 3, 4)}
    results, orders = [], []
    for seat, workspace in enumerate(workspaces):
        directory = workspace / f"seat-{seat}"
        require((directory / "public-transcript.json").read_bytes() == anchor, "public transcript differs by seat")
        result = read_json(directory / "result.json")
        results.append(result)
        logs = [json.loads(line) for line in (workspace / f"seat-{seat}.jsonl").read_bytes().splitlines()]
        room_events = [item for item in logs if item["event"] == "room_confirmed"]
        if room_confirmation is not None:
            require(len(logs) >= 3 and logs[0] == room_confirmation and room_events == [room_confirmation]
                    and logs[2]["event"] == "fund_confirmed", "room confirmation must precede seating and Fund")
            logs = logs[1:]
        else:
            require(not room_events, "room confirmation requires a committed room handoff")
        require(logs and logs[0]["event"] == "seated" and logs[0]["table"] == table and
                logs[0]["peer_count"] == seats - 1 and logs[0]["tls"] == "1.3", "incomplete mesh")
        require([item["shuffler"] for item in logs if item["event"] == "shuffle_verified"] == list(range(seats)),
                "a player did not verify every shuffle")
        require([item["count"] for item in logs if item["event"] == "keys_verified"] == [seats],
                "a player did not verify every registration")
        dealt, = [item for item in logs if item["event"] == "private_deal_verified"]
        require(set(dealt) == {"event", "outpoint", "verified_hole_cards", "received_private_shares"} and
                dealt["verified_hole_cards"] == 2 and dealt["received_private_shares"] == 2 * (seats - 1), "invalid private-deal receipt")
        opened = [item for item in logs if item["event"] == "public_shares_received"]
        require([(item["street"], item["shares"]) for item in opened] == [(1, 3 * seats), (2, seats), (3, seats), (4, 2 * seats * seats)],
                "incorrect public opening batches")
        for item in opened:
            waits[item["street"]].append(item["wait_ms"])
        actions = [item for item in logs if item["event"] == "action_verified"]
        preflop = [item["actor"] for item in actions if item["move"] in ("raise_to", "call")]
        checks = [[item["actor"] for item in actions if item["move"] == "check" and item["street"] == street]
                  for street in (1, 2, 3)]
        orders.append({"preflop": preflop, "checks_by_street": checks})
        require(logs[-1] == {"event": "settlement_verified", **result}, "terminal log differs from result")
    require(all(result == results[0] for result in results), "players disagree on the verified settlement")
    require(results[0] == {key: summary[key] for key in results[0]}, "summary differs from player results")
    waits = {street: {"min": min(samples), "median": median(samples), "max": max(samples)} for street, samples in waits.items()}
    require(all(order == orders[0] for order in orders), "players disagree on betting position")
    return transcript, sha256(anchor).hexdigest(), waits, orders[0]


def verify_transactions(workspaces, fixture, summary, transcript, order, sat_per_kb=None):
    seats = transcript["invitation"]["player_count"]
    def chain(seat):
        with gzip.open(workspaces[seat] / f"seat-{seat}/public-chain.json.gz", "rt") as file:
            return json.load(file)

    trace = chain(0)
    require(all(chain(seat) == trace for seat in range(1, seats)), "players selected different chain events")
    history = trace["transactions"]
    txs = {txid: Transaction.parse(bytes.fromhex(raw)) for txid, raw in history.items()}
    require(all(tx.txid() == txid for txid, tx in txs.items()), "incorrect transaction archive index")
    source = fixture_funding(fixture, seats)
    require(txs[source.txid()] == source, "wrong public funding source")
    if "room_commitment" in transcript["invitation"]:
        require(transcript["invitation"]["funding_source"] == source.txid(), "room handoff names a different funding source")
    events = trace["events"]
    require(events[0]["receipt"]["parent_txids"] == [source.txid()], "Fund spends a different funding grant")
    require([event["label"] for event in events[:2]] == ["fund", "activate"], "missing setup spends")
    opening = txs[events[1]["receipt"]["txid"]].outputs[0].script[2:102]
    small = 0 if seats == 2 else 1
    big = small + 1
    actor = (big + 1) % seats
    stakes = [1000 if seat == small else 2000 if seat == big else 0 for seat in range(SEATS)]
    require(opening[:32].hex() == transcript["hand_id"] and opening[34] == actor and
            list(unpack_from("<6Q", opening, 52)) == stakes, "wrong button, blinds or first actor")
    preflop = [event for event in events if event["label"] in ("raise_to", "call")]
    require(len(preflop) >= seats and preflop[-1]["label"] == "call" and
            order["preflop"] == [(actor + offset) % seats for offset in range(len(preflop))], "wrong preflop action order")
    if "player_pids" in summary:
        require(len(preflop) == seats, "automatic profile expected one raise and a call from every other seat")
    closing_call = preflop[-1]
    closing_lock = txs[closing_call["receipt"]["txid"]].outputs[0].script
    all_in = unpack_from("<Q", closing_lock, 46)[0] == 10_000
    check_order = [] if all_in else [*range(1, seats), 0]
    require(order["checks_by_street"] == [check_order] * 3, "wrong postflop action order")
    order.update(button=0, small_blind=small, big_blind=big)
    spends = set()
    heights = {}
    size_by_action = defaultdict(Counter)
    for height, event in enumerate(events, fixture["source_height"] + 1):
        receipt = event["receipt"]
        tx = txs[receipt["txid"]]
        inputs = {(item.txid, item.vout) for item in tx.inputs}
        require(not spends.intersection(inputs), "public trace reuses a spent input")
        spends.update(inputs)
        parents = [history[txid] for txid in receipt["parent_txids"]]
        utxo_heights = [heights.get(item.txid, fixture["source_height"]) for item in tx.inputs]
        raw = tx.serialize()
        checked = validate_spend({"schema": REQUEST_SCHEMA, "transaction_hex": raw.hex(), "parents": parents,
                                  "utxo_heights": utxo_heights, "spend_height": height,
                                  "activation_height": fixture["activation_height"]})
        require(checked["status"] == "accepted" and json.loads(encode(checked)) == receipt,
                f"independent chain-gang replay differs at {event['label']}")
        heights[tx.txid_wire()] = height
        if sat_per_kb is not None:
            size_by_action[event["label"]].update(
                count=1, bytes=len(raw), estimated_fee_sat=(len(raw) * sat_per_kb + 999) // 1000,
                locking_script_bytes=sum(len(out.script) for out in tx.outputs),
                unlocking_script_bytes=sum(len(item.script) for item in tx.inputs),
            )
    settled = txs[summary["settlement"]]
    require(events[-1]["label"] == "settle" and events[-1]["receipt"]["txid"] == settled.txid() and
            len(settled.inputs) == 2 + 4 * seats and len(settled.outputs) == seats + 1 and
            f"{settled.inputs[0].txid[::-1].hex()}:{settled.inputs[0].vout}" == summary["game_outpoint"], "wrong terminal spend")
    payment_outputs = [{"sats": out.value, "script": out.script.hex()} for out in settled.outputs[:-1]]
    require(payment_outputs == summary["payments"] and sum(item["sats"] for item in payment_outputs) == source.outputs[0].value and
            {item["script"] for item in payment_outputs} == {item["payout_script"] for item in transcript["invitation"]["roster"]},
            "wrong funded recipients or amounts")
    require(len(events) == summary["verified_spends"], "incorrect spend count")
    return Counter(event["label"] for event in events), events[-1]["receipt"]["engine"], size_by_action


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--seat-dir", action="append", type=Path,
                        help="offline records per seat, in seat order, including room-ready.json for hosted rooms")
    parser.add_argument("--fixture", type=Path, default=HERE / "fixtures/chain.json")
    parser.add_argument("--sat-per-kb", type=int, help="report serialized sizes and estimate fees per 1,000 bytes")
    args = parser.parse_args()
    if args.sat_per_kb is not None and args.sat_per_kb < 0:
        parser.error("--sat-per-kb must be nonnegative")
    work = args.workspace
    table = work / "table.json"
    if args.seat_dir:
        workspaces = args.seat_dir
        seats = len(workspaces)
        require(2 <= seats <= SEATS and len({path.resolve() for path in workspaces}) == seats,
                "supply a distinct record directory for every active seat")
        summary = {**read_json(workspaces[0] / "seat-0/result.json"), "players_agreed": seats}
    elif table.is_file():
        summary = {**read_json(work / "seat-0/result.json"), "players_agreed": read_json(table)["seats"]}
    else:
        summary = read_json(work / "summary.json")
        require(len(set(summary["player_pids"])) == summary["players_agreed"], "runner did not start distinct players")
    if not args.seat_dir:
        seats = summary["players_agreed"]
        require(type(seats) is int and 2 <= seats <= SEATS, "invalid observed table size")
        workspaces = [work] * seats
    transcript, transcript_hash, waits, order = verify_observers(workspaces, summary)
    if args.seat_dir and "room_commitment" not in transcript["invitation"]:
        require(all(read_json(path / "table.json")["seats"] == seats for path in workspaces),
                "record directories disagree on player count")
    counts, engine, size_by_action = verify_transactions(workspaces, read_json(args.fixture), summary, transcript, order,
                                                       args.sat_per_kb)
    result = {**summary, "hand_id": transcript["hand_id"], "deck": transcript["deck"],
              "transcript_sha256": transcript_hash, "public_share_wait_ms": waits, "action_order": order,
              "independent_chain_gang": engine, "spend_counts": dict(counts)}
    if "room_commitment" in transcript["invitation"]:
        result.update({key: transcript["invitation"][key] for key in ("room_commitment", "chain_backend", "funding_source")})
    if args.sat_per_kb is not None:
        totals = Counter()
        for size in size_by_action.values():
            totals.update(size)
        result["size_report"] = {"sat_per_kb": args.sat_per_kb, "by_action": size_by_action, "totals": totals}
    work.mkdir(parents=True, exist_ok=True)
    (work / "verified.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
