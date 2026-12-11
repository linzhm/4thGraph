"""Run a standalone Poker table or confirm a private Testnet room."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from mesh import SEATS, parse_endpoint, require


HERE = Path(__file__).resolve().parent


def initialize_table(table, seats, proof_compilation=None):
    table.mkdir(mode=0o700, parents=True)
    (table / "invitations").mkdir(mode=0o700)
    settings = {"seats": seats}
    if proof_compilation is not None:
        settings["proof_compilation"] = proof_compilation
    (table / "table.json").write_text(json.dumps(settings) + "\n")


def run_player(args, *options):
    command = [sys.executable, str(HERE / "player.py"), str(args.seat), str(args.table), str(args.crypto),
               str(args.package), *options]
    with (args.table / f"seat-{args.seat}.jsonl").open("x") as public_log:
        return subprocess.run(command, stdout=public_log).returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create", help="create a fresh table directory")
    create.add_argument("table", type=Path)
    create.add_argument("--seats", type=int, choices=range(2, SEATS + 1), default=2)
    join = commands.add_parser("join", help="run one interactive seat in this terminal")
    direct = commands.add_parser("direct", help="run one seat with manually exchanged public invitations")
    room_create = commands.add_parser("room-create", help="write public terms for a private Testnet room")
    room_create.add_argument("room", type=Path)
    room_create.add_argument("--seats", type=int, choices=range(2, SEATS + 1), default=2)
    room_create.add_argument("--checkpoint-height", type=int, required=True)
    room_create.add_argument("--checkpoint-hash", required=True)
    room_create.add_argument("--poker-manifest-sha256", required=True)
    room_create.add_argument("--allow-viewers", action="store_true", help="allow read-only viewers for this room")
    room_join = commands.add_parser("room-join", help="confirm Testnet room terms with all invited seats")
    room_join.add_argument("--room", type=Path, required=True)
    room_join.add_argument("--hosted-fixture", type=parse_endpoint, metavar="127.0.0.1:PORT",
                           help="wait for the local Poker App to continue with the synthetic chain fixture")
    for client in (join, direct, room_join):
        client.add_argument("table", type=Path)
        client.add_argument("seat", type=int)
        client.add_argument("crypto", type=Path)
        client.add_argument("package", type=Path)
    for client in (join, direct):
        client.add_argument("--poker-manifest-sha256", help="require Poker v1 identity and this compiler package manifest hash")
    for client in (direct, room_join):
        client.add_argument("--listen", type=parse_endpoint, required=True, metavar="IPv4:PORT")
    direct.add_argument("--seats", type=int, choices=range(2, SEATS + 1), default=2)
    for entry in (create, direct):
        compilation = entry.add_mutually_exclusive_group()
        compilation.add_argument("--indexed-loop", dest="proof_compilation", action="store_const", const="indexed-loop",
                                 help="use indexed Script proof loops")
        compilation.add_argument("--compact-ranking", dest="proof_compilation", action="store_const", const="compact-ranking",
                                 help="use indexed proof loops and compact showdown rankings")
        compilation.add_argument("--compact-lanes", dest="proof_compilation", action="store_const", const="compact-lanes",
                                 help="also share card reconstruction across proof lanes")
        compilation.add_argument("--paired-windows", dest="proof_compilation", action="store_const", const="paired-windows",
                                 help="also group proof arithmetic into two-bit windows")
    args = parser.parse_args()
    if args.command == "room-create":
        from room import create_room

        terms = create_room(args.room, args.seats, args.checkpoint_height, args.checkpoint_hash,
                            args.poker_manifest_sha256, allow_viewers=args.allow_viewers)
        print(f"Created private {args.seats}-seat Testnet room {terms['room_code']} at {args.room.resolve()}")
        return 0
    if args.command == "room-join":
        options = []
        if args.hosted_fixture is not None:
            callback_host, callback_port = args.hosted_fixture
            require(callback_host == "127.0.0.1" and callback_port <= 32767,
                    "hosted fixture requires 127.0.0.1 and a port from 1 to 32767")
            options.extend((str(HERE / "fixtures/chain.json"), "--hosted-fixture", f"{callback_host}:{callback_port}"))
        args.table.mkdir(mode=0o700, parents=True)
        (args.table / "invitations").mkdir(mode=0o700)
        host, port = args.listen
        return run_player(args, *options, "--room", str(args.room), "--listen", f"{host}:{port}")
    if args.command == "create":
        initialize_table(args.table, args.seats, args.proof_compilation)
        print(f"Created {args.seats}-seat table at {args.table.resolve()}")
        return 0
    player_options = []
    if args.command == "direct":
        seats, proof_compilation = args.seats, args.proof_compilation
        host, port = args.listen
        player_options = ["--listen", f"{host}:{port}"]
    else:
        settings = json.loads((args.table / "table.json").read_bytes())
        seats, proof_compilation = settings["seats"], settings.get("proof_compilation")
    require(type(seats) is int and 2 <= seats <= SEATS and 0 <= args.seat < seats, "seat outside the active table")
    require(proof_compilation in (None, "indexed-loop", "compact-ranking", "compact-lanes", "paired-windows"),
            "unknown table proof compilation")
    if args.command == "direct":
        initialize_table(args.table, seats, proof_compilation)
    if proof_compilation:
        player_options.append(f"--{proof_compilation}")
    if args.poker_manifest_sha256 is not None:
        player_options.extend(("--poker-manifest-sha256", args.poker_manifest_sha256))
    return run_player(args, str(HERE / "fixtures/chain.json"), "--seats", str(seats), "--interactive", *player_options)


if __name__ == "__main__":
    sys.exit(main())
