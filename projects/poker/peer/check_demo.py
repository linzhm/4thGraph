"""Play one real CLI hand in two pseudo-terminals and replay its public trace."""

import argparse
from contextlib import ExitStack
import errno
import gzip
import json
import os
from pathlib import Path
import pty
import re
from select import select
from shutil import copyfile
import signal
import socket
import subprocess
import sys
import termios
from time import monotonic


HERE = Path(__file__).resolve().parent


class SeatTerminal:
    def __init__(self, stack, command):
        self.master, slave = pty.openpty()
        stack.callback(os.close, self.master)
        attributes = termios.tcgetattr(slave)
        attributes[3] &= ~termios.ECHO
        termios.tcsetattr(slave, termios.TCSANOW, attributes)
        try:
            self.process = stack.enter_context(subprocess.Popen(command, stdin=slave, stdout=slave, stderr=slave,
                                                                 start_new_session=True))
        finally:
            os.close(slave)
        stack.callback(self.stop)
        self.output = ""
        self.position = 0

    def stop(self):
        if self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGTERM)

    def read(self):
        try:
            data = os.read(self.master, 4096)
        except OSError as error:
            if error.errno != errno.EIO:
                raise
            return False
        self.output += data.decode("utf-8", errors="replace")
        return bool(data)

    def expect(self, pattern, timeout=90):
        limit = monotonic() + timeout
        while True:
            found = re.compile(pattern).search(self.output, self.position)
            if found:
                self.position = found.end()
                return found
            remaining = limit - monotonic()
            if remaining <= 0 or not select([self.master], [], [], remaining)[0] or not self.read():
                raise RuntimeError(f"seat {self.process.args[4]} did not display {pattern!r}")

    def enter(self, action):
        os.write(self.master, (action + "\n").encode())


def public_events(table, seat):
    return [json.loads(line) for line in (table / f"seat-{seat}.jsonl").read_text().splitlines()]


def direct_terminals(stack, demo, tables, crypto, package, compilation=(), duplicate=False):
    with socket.socket() as first, socket.socket() as second:
        first.bind(("127.0.0.1", 0))
        port = first.getsockname()[1]
        second.bind(("127.0.0.2", port))
    endpoints = [f"127.0.0.1:{port}", f"127.0.0.{1 if duplicate else 2}:{port}"]
    terminals = [SeatTerminal(stack, [*demo, "direct", table, str(seat), crypto, package,
                                     "--listen", endpoints[seat], *compilation])
                 for seat, table in enumerate(tables)]
    pins = [terminal.expect(r"Share separately with peers \| ([0-9.:]+ [0-9a-f]{66} [0-9a-f]{64})")[1].split()
            for terminal in terminals]
    for seat, terminal in enumerate(terminals):
        other = 1 - seat
        terminal.expect(rf"Confirm seat {other} \|")
        copyfile(tables[other] / f"invitations/{other}.json", tables[seat] / f"invitations/{other}.json")
    return terminals, pins


def check_rejected_invites(demo, root, crypto, package, compilation):
    for scenario, error in (("mismatch", "invitation pin mismatch"), ("duplicate", "duplicate invited endpoint")):
        tables = [root / scenario / str(seat) for seat in range(2)]
        with ExitStack() as stack:
            terminals, pins = direct_terminals(stack, demo, tables, crypto, package, compilation,
                                               duplicate=scenario == "duplicate")
            if scenario == "mismatch":
                pins[0][1], pins[1][2] = "02" + "00" * 32, "00" * 32
            for seat, terminal in enumerate(terminals):
                terminal.enter(" ".join(pins[1 - seat]))
            for seat, terminal in enumerate(terminals):
                terminal.expect(re.escape(error))
                assert terminal.process.wait(timeout=10) != 0
                assert not public_events(tables[seat], seat)
                assert not (tables[seat] / f"seat-{seat}/tls.key").exists()
        print(f"{scenario} invitations rejected by both seats before seating or private deal")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("table", type=Path)
    parser.add_argument("crypto", type=Path)
    parser.add_argument("package", type=Path)
    parser.add_argument("--direct", action="store_true", help="use separate record directories and manual invitations")
    parser.add_argument("--poker-manifest-sha256", help="require Poker v1 identity and this compiler package manifest hash")
    profiles = parser.add_mutually_exclusive_group()
    for flag in ("--indexed-loop", "--compact-ranking", "--compact-lanes", "--paired-windows"):
        profiles.add_argument(flag, dest="compilation", action="store_const", const=(flag,), default=())
    args = parser.parse_args()
    package_options = () if args.poker_manifest_sha256 is None else ("--poker-manifest-sha256", args.poker_manifest_sha256)
    direct_options = args.compilation + package_options
    demo = [sys.executable, str(HERE / "demo.py")]
    if args.direct:
        args.table.mkdir(parents=True)
        tables = [args.table / "direct" / str(seat) for seat in range(2)]
    else:
        subprocess.run([*demo, "create", args.table, "--seats", "2", *args.compilation], check=True)
        tables = [args.table] * 2
    with ExitStack() as stack:
        if args.direct:
            (first, second), pins = direct_terminals(stack, demo, tables, args.crypto, args.package, direct_options)
            # Confirm the dialing seat first so it can wait while the listener operator finishes.
            second.enter(" ".join(pins[0]))
            first.enter(" ".join(pins[1]))
        else:
            first, second = [SeatTerminal(stack, [*demo, "join", args.table, str(seat), args.crypto, args.package,
                                                  *package_options])
                             for seat in range(2)]
        own = [terminal.expect(rf"Your hole cards \(seat {seat}\) \| ([2-9TJQKA][CDHS] [2-9TJQKA][CDHS])\r?\n")[1]
               for seat, terminal in enumerate((first, second))]
        first.expect(r"Your action \(raise_to TOTAL \[4000-10000\]\)")
        second.expect(r"Preflop \| Board \(none\) \| Next action by seat 0")
        first.enter("raise_to 1")
        rejected = first.expect(r"Rejected \(outside legal raise range\)\. Still at ([0-9a-f]{64}:0)")[1]
        first.expect(r"Your action \(raise_to")
        for seat in range(2):
            assert not any(event["event"] == "action_verified" for event in public_events(tables[seat], seat))
        first.enter("raise_to 5873")
        second.expect(r"Your action \(call(?:, [^\r\n]*)?\)")
        second.enter("call")
        for street in ("Flop", "Turn", "River"):
            for terminal, actor in ((second, 1), (first, 0)):
                terminal.expect(rf"{street} \| Board [2-9TJQKA][CDHS].*\| Next action by seat {actor}")
                terminal.expect(r"Your action \(check\)")
                assert "Showdown seat" not in terminal.output
                terminal.enter("check")
        settlements, payments = [], []
        for seat, terminal in enumerate((first, second)):
            for owner in range(2):
                assert terminal.expect(rf"Showdown seat {owner} \| ([2-9TJQKA][CDHS] [2-9TJQKA][CDHS])")[1] == own[owner]
            settlements.append(terminal.expect(r"Settlement ([0-9a-f]{64}) \| Confirmed by all 2 seats")[1])
            payments.append([int(terminal.expect(rf"Paid seat {recipient} \| (\d+) synthetic sats")[1]) for recipient in range(2)])
            assert terminal.process.wait(timeout=10) == 0
            assert re.findall(r"Your hole cards \(seat (\d+)\)", terminal.output) == [str(seat)]
            public_log = (tables[seat] / f"seat-{seat}.jsonl").read_text()
            assert all(hand not in public_log for hand in own)
        assert settlements[0] == settlements[1] and payments[0] == payments[1] and sum(payments[0]) == 520_000

    with gzip.open(tables[0] / "seat-0/public-chain.json.gz", "rt") as chain:
        events = json.load(chain)["events"]
    activation, first_action = events[1:3]
    assert rejected == f"{activation['receipt']['txid']}:0"
    assert first_action["label"] == "raise_to" and activation["receipt"]["txid"] in first_action["receipt"]["parent_txids"]
    replay = [sys.executable, str(HERE / "verify_run.py"), args.table]
    if args.direct:
        replay += ["--seat-dir", tables[0], "--seat-dir", tables[1]]
    subprocess.run(replay, check=True, stdout=subprocess.DEVNULL)
    print(f"Both terminals settled {settlements[0]} | Payouts {payments[0]} | Replayed {len(events)} spends")
    print("Illegal raise rejected at the same outpoint; each terminal saw only its own cards before showdown.")
    if args.direct:
        print("Both loopback IPs used the same port with independent record directories.")
        check_rejected_invites(demo, args.table, args.crypto, args.package, direct_options)


if __name__ == "__main__":
    main()
