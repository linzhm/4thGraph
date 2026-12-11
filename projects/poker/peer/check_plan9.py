"""Play a local synthetic hand across both Plan 9 Poker applications."""

import argparse
from contextlib import ExitStack
from dataclasses import replace
import gzip
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
import socket
import subprocess
import sys

from fourthgraph.bsv.transaction import Transaction

from check_apps import SeatAppHost, PokerContractV1, seat_http
from check_demo import SeatTerminal, public_events
from plan9_poker import Poker9P
from room import read_room


HERE = Path(__file__).resolve().parent


def available_callbacks():
    with ExitStack() as stack:
        addresses = []
        for port in range(19520, 19620):
            stream = stack.enter_context(socket.socket())
            try:
                stream.bind(("127.0.0.1", port))
            except OSError:
                continue
            addresses.append(f"127.0.0.1:{port}")
            if len(addresses) == 2:
                return addresses
    raise RuntimeError("could not reserve both local Poker App callback ports")


def terminals_for_room(stack, args, plan, tables, callbacks):
    with socket.socket() as first, socket.socket() as second:
        first.bind(("127.0.0.1", 0))
        port = first.getsockname()[1]
        second.bind(("127.0.0.2", port))
    terminals = [SeatTerminal(stack, [sys.executable, str(HERE / "demo.py"), "room-join", table, str(seat),
                                     args.crypto, args.package, "--room", plan, "--hosted-fixture", callbacks[seat],
                                     "--listen", f"127.0.0.{seat + 1}:{port}"])
                 for seat, table in enumerate(tables)]
    pins = [terminal.expect(r"Share separately with peers \| ([0-9.:]+ [0-9a-f]{66} [0-9a-f]{64})")[1]
            for terminal in terminals]
    for seat, terminal in enumerate(terminals):
        other = 1 - seat
        terminal.expect(rf"Confirm seat {other} \|")
        name = Path("invitations") / f"{other}.json"
        copyfile(tables[other] / name, tables[seat] / name)
        terminal.enter(pins[other])
    digests = [terminal.expect(r"Room confirmation \| Type confirm ([0-9a-f]{64})")[1] for terminal in terminals]
    assert digests[0] == digests[1]
    for terminal in terminals:
        terminal.enter(f"confirm {digests[0]}")
    for terminal in terminals:
        terminal.expect(r"Room confirmed by all 2 seats \| Awaiting Poker App continuation")
    return terminals, digests[0]


def create_invite(args, contract):
    invites = args.output / "invites"
    adapter = SeatAppHost(contract, invites)
    with seat_http(adapter, []) as endpoint, Poker9P(args.host, args.components, f"http://{endpoint}/seat") as app:
        result = app.request("poker-room",
                             {"operation": "create-invite", "seats": 2, "checkpoint_height": 1_800_000,
                              "checkpoint_hash": "01" * 32, "manifest_sha256": contract.manifest_sha256})
    assert result["status"] == "invitation_created", result
    plan = invites / f"{result['terms']['room_code']}.json"
    assert read_room(plan) == result["terms"]
    return plan


def continue_room(apps, digest, commitment, tables):
    request = {"operation": "continue-room", "manifest_sha256": digest, "room_commitment": commitment}
    for app in apps:
        assert app.request("poker-room", {"operation": "room-status", "room_commitment": commitment}) == {
            "status": "room_confirmed", "commitment": commitment, "seat_count": 2, "funding_authorized": False,
        }
    rejected = apps[0].request("poker", {**request, "room_commitment": "01" * 32})
    assert rejected["error"]["code"] == "room_absent", rejected
    receipts = [table / f"seat-{seat}/room-ready.json" for seat, table in enumerate(tables)]
    for receipt in receipts:
        receipt.rename(receipt.with_suffix(".held"))
    try:
        assert apps[0].request("poker", request)["view"] == {"status": "continuing", "backend": "fixture"}
        assert all([row["event"] for row in public_events(table, seat)] == ["room_confirmed"]
                   for seat, table in enumerate(tables))
        assert apps[1].request("poker", request)["view"] == {"status": "continuing", "backend": "fixture"}
    finally:
        for receipt in receipts:
            receipt.with_suffix(".held").rename(receipt)
    print("Both Plan 9 apps opened the same live room; conflicting room ID and one-seat continuation did not fund")


def opening_raise(apps, terminals, digest, tables):
    for seat, terminal in enumerate(terminals):
        terminal.expect(rf"Your hole cards \(seat {seat}\) \| [2-9TJQKA][CDHS] [2-9TJQKA][CDHS]")
    terminals[0].expect(r"Your opening action \| Poker App")
    terminals[1].expect(r"Preflop \| Board \(none\) \| Next action by seat 0")
    events = public_events(tables[0], 0)
    point, = (row["outpoint"] for row in events if row["event"] == "activate_confirmed")
    base = {"manifest_sha256": digest, "outpoint": point}
    for app in apps:
        legal = app.request("poker", {**base, "operation": "legal-actions"})
        assert legal["view"]["moves"] == ["raise_to"] and legal["view"]["seat"] == 0, legal
    request = {**base, "operation": "build-candidate", "move": "raise_to", "total_sats": 5873}
    view = apps[0].request("poker", request)["view"]
    raw = bytes.fromhex(view["unsigned_tx"])
    assert view["successor"]["sequence"] == 1 and view["successor"]["price"] == 5873
    signed = {**base, "operation": "submit-raise", "total_sats": 5873, "candidate_sha256": sha256(raw).hexdigest()}
    rejected = apps[0].request("poker", {**signed, "candidate_sha256": "00" * 32})
    assert rejected["error"]["code"] == "illegal_action", rejected
    assert not any(row["event"] == "action_verified" for row in public_events(tables[0], 0))
    rejected = apps[1].request("poker", signed)
    assert rejected["error"]["code"] == "illegal_action", rejected
    assert apps[0].request("poker", signed)["view"] == {"status": "accepted", "backend": "fixture"}
    terminals[0].expect(r"Verified seat 0 \| raise_to 5873")
    terminals[1].expect(r"Your action \(call(?:, [^\r\n]*)?\)")
    assert apps[0].request("poker", {**base, "operation": "legal-actions"})["error"]["code"] == "stale_outpoint"
    terminals[1].enter("call")
    return point, raw


def finish_hand(terminals):
    for street in ("Flop", "Turn", "River"):
        for actor in (1, 0):
            terminal = terminals[actor]
            terminal.expect(rf"{street} \| Board [2-9TJQKA][CDHS].*\| Next action by seat {actor}")
            terminal.expect(r"Your action \(check\)")
            terminal.enter("check")
    receipts = []
    for terminal in terminals:
        settlement = terminal.expect(r"Settlement ([0-9a-f]{64}) \| Confirmed by all 2 seats")[1]
        payments = [int(terminal.expect(rf"Paid seat {seat} \| (\d+) synthetic sats")[1]) for seat in range(2)]
        assert terminal.process.wait(timeout=10) == 0
        receipts.append((settlement, payments))
    assert receipts[0] == receipts[1] and sum(receipts[0][1]) == 520_000
    return receipts[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("output", "host", "components", "package", "crypto"):
        parser.add_argument(argument, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    digest = sha256((args.package / "manifest.json").read_bytes()).hexdigest()
    contract = PokerContractV1(args.package, 2, manifest_sha256=digest)
    contract.require_paired_windows()
    invitation = create_invite(args, contract)
    tables = [args.output / f"terminal-{seat}" for seat in range(2)]
    callbacks = available_callbacks()
    with ExitStack() as stack:
        terminals, commitment = terminals_for_room(stack, args, invitation, tables, callbacks)
        apps = [stack.enter_context(Poker9P(args.host, args.components, f"http://{endpoint}/seat"))
                for endpoint in callbacks]
        continue_room(apps, digest, commitment, tables)
        point, raw = opening_raise(apps, terminals, digest, tables)
        settlement, payments = finish_hand(terminals)

    with gzip.open(tables[0] / "seat-0/public-chain.json.gz", "rt") as archive:
        trace = json.load(archive)
    first_raise = trace["events"][2]
    assert first_raise["label"] == "raise_to" and point.split(":")[0] in first_raise["receipt"]["parent_txids"]
    spend = Transaction.parse(bytes.fromhex(trace["transactions"][first_raise["receipt"]["txid"]]))
    assert replace(spend, inputs=tuple(replace(item, script=b"") for item in spend.inputs)).serialize() == raw
    subprocess.run([sys.executable, str(HERE / "verify_run.py"), args.output,
                    "--seat-dir", tables[0], "--seat-dir", tables[1]], check=True, stdout=subprocess.DEVNULL)
    verified = json.loads((args.output / "verified.json").read_bytes())
    assert verified["room_commitment"] == commitment and verified["settlement"] == settlement
    print(f"Plan 9 opening raise matched {len(raw)} unsigned bytes of the signed spend")
    print(f"Same synthetic settlement {settlement} | Payments {payments} | Independently replayed {len(trace['events'])} spends")


if __name__ == "__main__":
    main()
