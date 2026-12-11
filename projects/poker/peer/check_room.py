"""Check private room CLI confirmation on loopback without starting a hand."""

import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
import socket
import subprocess
import sys
from types import SimpleNamespace

from check_demo import SeatTerminal, public_events
from mesh import encode
from room import confirm_room, read_room


HERE = Path(__file__).resolve().parent
DEMO = [sys.executable, str(HERE / "demo.py")]


def check_room(root, seats, crypto, package, manifest, result, *, invitation=None):
    root.mkdir(parents=True)
    room = root / "room.json"
    if invitation is not None:
        copyfile(invitation, room)
    else:
        # These synthetic checkpoint fields are only compared among local peers.
        subprocess.run([*DEMO, "room-create", room, "--seats", str(seats), "--checkpoint-height", "1800000",
                        "--checkpoint-hash", "01" * 32, "--poker-manifest-sha256", manifest], check=True)
    rooms = [room] * seats
    if result in ("checkpoint_mismatch", "viewer_mismatch"):
        changed = read_room(room)
        if result == "checkpoint_mismatch":
            changed["network"]["checkpoint"]["height"] += 1
        else:
            changed["allow_viewers"] = True
        rooms[1] = root / "different-terms.json"
        rooms[1].write_bytes(encode(changed))

    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    tables = [root / f"terminal-{seat}" for seat in range(seats)]
    with ExitStack() as stack:
        terminals = [SeatTerminal(stack, [*DEMO, "room-join", table, str(seat), crypto, package,
                                        "--room", rooms[seat], "--listen", f"127.0.0.{seat + 1}:{port}"])
                     for seat, table in enumerate(tables)]
        pins = [terminal.expect(r"Share separately with peers \| ([0-9.:]+ [0-9a-f]{66} [0-9a-f]{64})")[1]
                for terminal in terminals]
        for seat, terminal in enumerate(terminals):
            for peer in range(seats):
                if peer != seat:
                    terminal.expect(rf"Confirm seat {peer} \|")
                    invite = Path("invitations") / f"{peer}.json"
                    copyfile(tables[peer] / invite, tables[seat] / invite)
                    terminal.enter(pins[peer])

        receipts = [table / f"seat-{seat}/room-ready.json" for seat, table in enumerate(tables)]
        if result in ("checkpoint_mismatch", "viewer_mismatch"):
            for terminal in terminals:
                terminal.expect("peers disagree on room_terms")
        else:
            digests = [terminal.expect(r"Room confirmation \| Type confirm ([0-9a-f]{64})")[1]
                       for terminal in terminals]
            assert len(set(digests)) == 1
            for seat, terminal in enumerate(terminals[:-1]):
                terminal.enter(f"confirm {digests[seat]}")
            assert not any(receipt.exists() for receipt in receipts)
            if result == "confirmed":
                terminals[-1].enter(f"confirm {digests[-1]}")
                for terminal in terminals:
                    terminal.expect(rf"Room confirmed by all {seats} seats \| Testnet hand pending")
            else:
                terminals[-1].enter("decline")
                terminals[-1].expect("room declined by local seat")

        codes = [terminal.process.wait(timeout=10) for terminal in terminals]
        events = [public_events(table, seat) for seat, table in enumerate(tables)]
        if result == "confirmed":
            assert codes == [0] * seats
            assert all(receipt.read_bytes() == receipts[0].read_bytes() for receipt in receipts)
            ready = json.loads(receipts[0].read_bytes())
            assert ready["commitment"] == digests[0] == sha256(encode({"terms": ready["terms"], "roster": ready["roster"]})).hexdigest()
            assert [peer["seat"] for peer in ready["roster"]] == list(range(seats))
            assert [" ".join((peer["endpoint"], peer["identity_key"], peer["certificate_sha256"]))
                    for peer in ready["roster"]] == pins
            assert all(trace == [{"event": "room_confirmed", "commitment": ready["commitment"],
                                  "player_count": seats, "peer_count": seats - 1}] for trace in events)
        else:
            assert all(codes) and not any(receipt.exists() for receipt in receipts) and not any(events)
        for seat, table in enumerate(tables):
            names = {item.name for item in (table / f"seat-{seat}").iterdir()}
            expected = {"tls.crt", "room-ready.json"} if result == "confirmed" else {"tls.crt"}
            assert names == expected and not (table / "table.json").exists()
        print(f"{seats} seats: {result}; no funding, shuffle or private deal")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("crypto", type=Path)
    parser.add_argument("package", type=Path)
    args = parser.parse_args()
    manifest = sha256((args.package / "manifest.json").read_bytes()).hexdigest()
    for seats in range(2, 7):
        check_room(args.output / f"confirmed-{seats}", seats, args.crypto, args.package, manifest, "confirmed")
    for outcome in ("declined", "checkpoint_mismatch", "viewer_mismatch"):
        check_room(args.output / f"{outcome}-2", 2, args.crypto, args.package, manifest, outcome)

    wrong = read_room(args.output / "confirmed-2/room.json")
    wrong["poker_contract"]["version"] += 1
    bad_room = args.output / "unsupported-contract.json"
    bad_room.write_bytes(encode(wrong))
    table = args.output / "wrong-contract"
    failed = subprocess.run([*DEMO, "room-join", table, "0", args.crypto, args.package,
                             "--room", bad_room, "--listen", "127.0.0.1:19406"], capture_output=True, text=True, timeout=10)
    assert failed.returncode != 0 and "unsupported room terms, network, rules or contract" in failed.stderr
    assert not list((table / "invitations").iterdir()) and not public_events(table, 0)
    print("unsupported contract version: rejected before inviting peers")

    terms = read_room(args.output / "confirmed-6/room.json")
    mesh = SimpleNamespace(seat=0, invites=[{"seat": index} for index in range(6)],
                           peers={peer: None for peer in range(1, 5)})
    try:
        confirm_room(mesh, terms, None, None)
    except ValueError as error:
        assert "every invited peer connection" in str(error)
    else:
        raise AssertionError("a missing authenticated link did not stop room confirmation")
    print("missing six-seat link: rejected before any confirmation exchange")


if __name__ == "__main__":
    main()
