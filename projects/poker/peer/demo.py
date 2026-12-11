"""Create a standalone offline Poker table or join it from one terminal."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from mesh import SEATS, parse_endpoint, require


HERE = Path(__file__).resolve().parent


def initialize_table(table, seats):
    table.mkdir(mode=0o700, parents=True)
    (table / "invitations").mkdir(mode=0o700)
    (table / "table.json").write_text(json.dumps({"seats": seats}) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create", help="create a fresh table directory")
    create.add_argument("table", type=Path)
    create.add_argument("--seats", type=int, choices=range(2, SEATS + 1), default=2)
    join = commands.add_parser("join", help="run one interactive seat in this terminal")
    direct = commands.add_parser("direct", help="run one seat with manually exchanged public invitations")
    for client in (join, direct):
        client.add_argument("table", type=Path)
        client.add_argument("seat", type=int)
        client.add_argument("crypto", type=Path)
        client.add_argument("package", type=Path)
    direct.add_argument("--listen", type=parse_endpoint, required=True, metavar="IPv4:PORT")
    direct.add_argument("--seats", type=int, choices=range(2, SEATS + 1), default=2)
    args = parser.parse_args()
    if args.command == "create":
        initialize_table(args.table, args.seats)
        print(f"Created {args.seats}-seat table at {args.table.resolve()}")
        return 0
    listen = []
    if args.command == "direct":
        seats = args.seats
        host, port = args.listen
        listen = ["--listen", f"{host}:{port}"]
    else:
        seats = json.loads((args.table / "table.json").read_bytes())["seats"]
    require(type(seats) is int and 2 <= seats <= SEATS and 0 <= args.seat < seats, "seat outside the active table")
    if listen:
        initialize_table(args.table, seats)
    command = [sys.executable, str(HERE / "player.py"), str(args.seat), str(args.table), str(args.crypto),
               str(args.package), str(HERE / "fixtures/chain.json"), "--seats", str(seats), "--interactive", *listen]
    with (args.table / f"seat-{args.seat}.jsonl").open("x") as public_log:
        return subprocess.run(command, stdout=public_log).returncode


if __name__ == "__main__":
    sys.exit(main())
