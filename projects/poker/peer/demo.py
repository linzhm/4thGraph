"""Create a standalone offline Poker table or join it from one terminal."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from mesh import SEATS, require


HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create", help="create a fresh table directory")
    create.add_argument("table", type=Path)
    create.add_argument("--seats", type=int, choices=range(2, SEATS + 1), default=2)
    join = commands.add_parser("join", help="run one interactive seat in this terminal")
    join.add_argument("table", type=Path)
    join.add_argument("seat", type=int)
    join.add_argument("crypto", type=Path)
    join.add_argument("package", type=Path)
    args = parser.parse_args()
    info = args.table / "table.json"
    if args.command == "create":
        args.table.mkdir(mode=0o700, parents=True)
        (args.table / "invitations").mkdir(mode=0o700)
        info.write_text(json.dumps({"seats": args.seats}) + "\n")
        print(f"Created {args.seats}-seat table at {args.table.resolve()}")
        return 0

    seats = json.loads(info.read_bytes())["seats"]
    require(type(seats) is int and 2 <= seats <= SEATS and 0 <= args.seat < seats, "seat outside the active table")
    command = [sys.executable, str(HERE / "player.py"), str(args.seat), str(args.table), str(args.crypto),
               str(args.package), str(HERE / "fixtures/chain.json"), "--seats", str(seats), "--interactive"]
    with (args.table / f"seat-{args.seat}.jsonl").open("x") as public_log:
        return subprocess.run(command, stdout=public_log).returncode


if __name__ == "__main__":
    sys.exit(main())
