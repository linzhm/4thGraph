"""Drive the native MOSAIC Poker commands on real pseudo-terminals."""

import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from check_apps import PokerContractV1, SeatAppHost, seat_http
from check_demo import SeatTerminal, public_events
from check_plan9 import HERE, available_callbacks, finish_hand, reach_final_check, terminals_for_room
from room import read_room


PREFLOP_STATE = r"Street preflop \| sequence 0 \| board \(none\) \| acting seat 0 \| to match 2000"


# Give the child a controlling terminal, then remove one inherited terminal
# descriptor. An implementation that reaches for /dev/tty could still run.
REDIRECT_TERMINAL = """
import fcntl
import os
import sys
import termios

fcntl.ioctl(0, termios.TIOCSCTTY, 0)
terminal = os.open('/dev/tty', os.O_RDWR)
assert os.isatty(terminal)
os.close(terminal)
print('Controlling terminal is available', file=sys.stderr, flush=True)
fd = int(sys.argv[1])
with open(os.devnull, 'rb' if fd == 0 else 'wb') as replacement:
    os.dup2(replacement.fileno(), fd)
os.execv(sys.argv[2], sys.argv[2:])
"""


def command(args, endpoint, *, viewer=None):
    target = "seat" if viewer is None else "viewer"
    flags = [] if viewer is None else ["--viewer", viewer]
    return [str(args.host.resolve()), "--root", args.components, "--target", f"http://{endpoint}/{target}", *flags]


def terminal_denials(args, endpoint, calls):
    host = command(args, endpoint)
    with ExitStack() as stack:
        for flag, error in (
            ("--interactive", "interactive mode requires the explicit --terminal-rw grant"),
            ("--terminal-rw", "--terminal-rw is only available with --interactive"),
        ):
            denied = SeatTerminal(stack, [*host, flag])
            denied.expect(error, timeout=8)
            assert denied.process.wait(timeout=8) != 0
        for fd in (0, 1):
            redirected = SeatTerminal(stack, [sys.executable, "-c", REDIRECT_TERMINAL, str(fd),
                                               *host, "--interactive", "--terminal-rw"])
            redirected.expect(r"Controlling terminal is available", timeout=8)
            redirected.expect(r"open the granted terminal", timeout=8)
            assert redirected.process.wait(timeout=8) != 0
    assert not calls


def interactive_client(stack, args, endpoint, *, viewer=None):
    return SeatTerminal(stack, [*command(args, endpoint, viewer=viewer), "--interactive", "--terminal-rw"])


def create_interactively(args, stack, contract):
    invites = args.output / "invites"
    calls = []
    adapter = SeatAppHost(contract, invites)
    with seat_http(adapter, calls) as endpoint:
        terminal_denials(args, endpoint, calls)
        print("Native terminal rejected mismatched grants and each redirected descriptor with a controlling tty")
        cli = interactive_client(stack, args, endpoint)
        checkpoint = "01" * 32
        cli.enter(f"create 2 1800000 {checkpoint} {contract.manifest_sha256} viewers")
        code = cli.expect(r"Room invitation created \| ([0-9a-f]{32}) \| seats 2 \| viewers on")[1]
        cli.enter("quit")
        assert cli.process.wait(timeout=10) == 0
    request, = calls
    assert request == {"operation": "create-invite", "seats": 2, "checkpoint_height": 1_800_000,
                       "checkpoint_hash": checkpoint, "manifest_sha256": contract.manifest_sha256,
                       "allow_viewers": True}
    plan = invites / f"{code}.json"
    terms = read_room(plan)
    assert terms["room_code"] == code and terms["seat_order"] == [0, 1] and terms["allow_viewers"] is True
    return plan


def continue_interactively(clients, commitment, digest, tables):
    for cli in clients:
        cli.enter(f"status {commitment}")
        cli.expect(rf"Room confirmed \| {commitment} \| seats 2")
    for seat, cli in enumerate(clients):
        cli.enter(f"continue {commitment} {digest}")
        cli.expect(r"Room continuation accepted")
        if seat == 0:
            assert all([row["event"] for row in public_events(table, index)] == ["room_confirmed"]
                       for index, table in enumerate(tables))


def opening_raise(client, viewer, terminals, digest, tables):
    hole_cards = [terminal.expect(rf"Your hole cards \(seat {seat}\) \| ([2-9TJQKA][CDHS] [2-9TJQKA][CDHS])")[1]
                  for seat, terminal in enumerate(terminals)]
    terminals[0].expect(r"Your opening action \| Poker App")
    terminals[1].expect(r"Preflop \| Board \(none\) \| Next action by seat 0")
    point, = (row["outpoint"] for row in public_events(tables[0], 0) if row["event"] == "activate_confirmed")
    client.enter(f"state {digest} {point}")
    client.expect(PREFLOP_STATE)
    client.expect(r"Moves \| raise_to")

    viewer.enter(f"state {digest} {point}")
    viewer.expect(r"Error \| viewer commands are watch, help and quit")
    viewer.enter("watch")
    viewer.expect(PREFLOP_STATE)
    assert "hole cards" not in viewer.output.lower() and not any(hand in viewer.output for hand in hole_cards)

    client.enter(f"act {digest} {point} raise_to 1")
    client.expect(r"Error \| illegal_action: raise is outside the legal range")
    client.enter(f"state {digest} {point}")
    client.expect(PREFLOP_STATE)
    client.expect(r"Moves \| raise_to")
    assert not any(row["event"] == "action_verified" for seat, table in enumerate(tables)
                   for row in public_events(table, seat))
    client.enter(f"act {digest} {point} raise_to 5873")
    client.expect(r"Opening raise accepted \| 5873 synthetic sats")
    terminals[0].expect(r"Verified seat 0 \| raise_to 5873")
    terminals[1].expect(r"Your action \(call(?:, [^\r\n]*)?\)")
    terminals[1].enter("call")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("output", "host", "components", "package", "crypto"):
        parser.add_argument(argument, type=Path)
    parser.set_defaults(allow_viewers=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    digest = sha256((args.package / "manifest.json").read_bytes()).hexdigest()
    contract = PokerContractV1(args.package, 2, manifest_sha256=digest)
    contract.require_paired_windows()
    tables = [args.output / f"terminal-{seat}" for seat in range(2)]
    callbacks = available_callbacks()
    with ExitStack() as stack:
        plan = create_interactively(args, stack, contract)
        terminals, commitment = terminals_for_room(stack, args, plan, tables, callbacks)
        clients = [interactive_client(stack, args, endpoint) for endpoint in callbacks]
        continue_interactively(clients, commitment, digest, tables)
        viewer = interactive_client(stack, args, callbacks[1], viewer=commitment)
        opening_raise(clients[0], viewer, terminals, digest, tables)
        for cli in [*clients, viewer]:
            cli.enter("quit")
            assert cli.process.wait(timeout=10) == 0
        reach_final_check(terminals, None)
        settlement, payments = finish_hand(terminals)

    subprocess.run([sys.executable, str(HERE / "verify_run.py"), args.output,
                    "--seat-dir", tables[0], "--seat-dir", tables[1]], check=True, stdout=subprocess.DEVNULL)
    verified = json.loads((args.output / "verified.json").read_bytes())
    assert verified["room_commitment"] == commitment and verified["settlement"] == settlement
    transcript = json.loads((tables[0] / "seat-0/public-transcript.json").read_bytes())
    payout_by_script = {item["script"]: item["sats"] for item in verified["payments"]}
    assert [payout_by_script[seat["payout_script"]] for seat in transcript["invitation"]["roster"]] == payments
    print(f"Native terminal commands opened and continued room {commitment} on both seats")
    print("Viewer rejected the player state command and saw only the public opening; illegal raise left the same state")
    print(f"Independent synthetic replay matched settlement {settlement} and payments {payments}")


if __name__ == "__main__":
    main()
