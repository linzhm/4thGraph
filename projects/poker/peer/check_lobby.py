"""Local CLI/9P acceptance for the Poker Lobby guest, with no chain or peer calls."""

import argparse
from contextlib import ExitStack
from hashlib import sha256
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from check_apps import PokerContractV1, SeatAppHost, seat_http
from check_demo import SeatTerminal
from plan9_poker import Poker9P


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path)
    parser.add_argument("components", type=Path)
    parser.add_argument("package", type=Path)
    parser.add_argument("--mosaic", type=Path, help="also exercise scoped Plan 9 mounts via cargo test")
    args = parser.parse_args()
    contract = PokerContractV1(args.package, 2)
    pins = dict(operation="create", seats=2, checkpoint_height=1800000, checkpoint_hash="01"*32,
                manifest_sha256=contract.manifest_sha256)
    calls = []
    with TemporaryDirectory() as directory, seat_http(SeatAppHost(contract, Path(directory)), calls) as endpoint:
        target = f"http://{endpoint}/seat"
        with Poker9P(args.host, args.components, target) as client:
            assert client.request("poker-lobby", {"operation": "list"}) == {"tables": []}
            assert "error" in client.request("poker-lobby", pins)
            forged = dict(operation="local-lobby", grant={"create": True}, request=pins)
            assert "error" in client.request("poker-lobby", forged)
        publisher = Poker9P(args.host, args.components, target)
        publisher.command.append("--lobby-create")
        with publisher as client:
            def call(**request):
                return client.request("poker-lobby", request)
            assert "error" in call(**dict(pins, seats=7))
            assert "error" in call(operation="list", grant={"create": True})
            first = call(**pins)
            second = call(**dict(pins, seats=6, allow_viewers=True))
            assert set(first) == {"source", "table", "seats", "registered", "game", "allow_viewers"}, first
            assert first["seats"] == 2 and second["seats"] == 6 and second["allow_viewers"]
            assert call(operation="list") == {"tables": [first, second]}
            table = first["table"]
            assert call(operation="status", table=table) == first
            assert "error" in call(operation="join", table=table)
            assert "error" in call(operation="handoff", table=table)
            assert call(operation="close", table=table) == {"closed": True}
            assert call(operation="list") == {"tables": [second]}
        with ExitStack() as stack:
            cli = SeatTerminal(stack, [args.host, "--root", args.components, "--target", target,
                                       "--lobby-create", "--interactive", "--terminal-rw"])
            cli.expect("poker> ")
            cli.enter("lobby list")
            cli.expect(r'\{"tables":\[\]\}')
            cli.enter(f"lobby create 2 1800000 {pins['checkpoint_hash']} {contract.manifest_sha256}")
            table = cli.expect(r'"table":"([a-f0-9]{32}-1)"')[1]
            cli.enter(f"lobby status {table}")
            cli.expect(f'"table":"{table}"')
            cli.enter(f"lobby close {table}")
            cli.expect('"closed":true')
            cli.enter("quit")
            assert cli.process.wait(timeout=10) == 0
        if args.mosaic:
            env = dict(os.environ, ROOM_COMPONENTS=str(args.components.resolve()), ROOM_CALLBACK=target,
                       ROOM_MANIFEST=contract.manifest_sha256,
                       ROOM_POKER_SHA256=sha256((args.components / "poker-app.wasm").read_bytes()).hexdigest())
            subprocess.run(["cargo", "test", "--locked", "--offline", "-p", "mosaic-poker-9p",
                            "candidate_handoff", "--", "--ignored"], cwd=args.mosaic, env=env, check=True)
        assert [c["operation"] for c in calls] == ["create-invite"] * (3 + bool(args.mosaic))
        print("PASS Lobby guest via 9P, two tables, restricted creation and admission")


if __name__ == "__main__":
    main()
