"""Use real local matchmaking and check the Poker gate after Lobby detaches.

The local seat callbacks deliberately have no live confirmed room or game.
No Node peer capability is injected, and no hand is started.
"""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from check_plan9 import PokerContractV1, available_callbacks
from check_room_mailbox import check as check_mailbox
from hosted_seat import HostedSeat
from plan9_poker import Poker9P


def check(args, root):
    lobby = root / "lobby"
    lobby.mkdir()
    match = check_mailbox(args, lobby)
    assert match["messagebox_stopped"] and match["lobbies_detached"], match
    assert match["pending_poker_entries"] == 2, match
    package = PokerContractV1(args.package, 2)
    package.require_paired_windows()
    status = {"operation": "entry-status"}
    clients = []
    with ExitStack() as stack:
        for seat, address in enumerate(available_callbacks()):
            prepared = lobby / f"proposal-{seat}.json"
            record = json.loads(prepared.read_bytes())
            assert record["seat"] == seat
            assert record["terms"]["room_code"] == match["room_code"]
            assert record["terms"]["poker_contract"] == package.identity
            state = root / f"game-{seat}"
            state.mkdir()
            host, port = address.split(":")
            callback = stack.enter_context(HostedSeat(package, state, (host, int(port)), seat))
            cli = Poker9P(args.host, args.components, f"http://{address}/seat")
            cli.command.extend(["--lobby-entry", "--lobby-match", str(prepared)])
            app = stack.enter_context(cli)
            absent = app.request("poker", status)
            assert absent["error"]["code"] == "entry_absent", absent
            joined = app.request("poker-lobby", {"operation": "join"})
            assert joined["registered"] == 2, joined
            pending = {
                "status": "awaiting_authenticated_peers",
                "table": joined["table"],
                "self_seat": seat,
                "seat_count": 2,
                "seated": False,
                "funding_authorized": False,
            }
            assert joined["entry"] == pending, joined
            clients.append((app, callback, pending))

        table = clients[0][2]["table"]
        assert table == clients[1][2]["table"]
        for app, _, _ in clients:
            assert app.request("poker-lobby", {"operation": "detach"}) == {"detached": True}
            detached = app.request("poker-lobby", {"operation": "list"})
            assert detached["error"]["code"] == "lobby_detached", detached

        for app, callback, pending in clients:
            result = app.request("poker", {
                "operation": "continue-room",
                "room_commitment": match["roster_sha256"],
                "manifest_sha256": package.manifest_sha256,
            })
            assert result["error"]["code"] == "room_absent", result
            result = app.request("poker", {
                "operation": "legal-actions",
                "outpoint": "01" * 32 + ":0",
                "manifest_sha256": package.manifest_sha256,
            })
            assert result["error"]["code"] == "stale_outpoint", result
            assert app.request("poker", status) == pending
            assert callback.receipt is None and callback.app.hand is None and not callback.requested.is_set()

    print(json.dumps({
        "table": table,
        "seats_waiting_for_authenticated_peers": 2,
        "messagebox_stopped": True,
        "lobbies_detached": True,
        "continue_room": "room_absent",
        "legal_actions": "stale_outpoint",
        "seated": False,
        "funding_authorized": False,
    }, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("server", "helper", "signer", "host", "components", "package"):
        parser.add_argument(argument, type=lambda path: Path(path).resolve(strict=True))
    args = parser.parse_args()
    with TemporaryDirectory(prefix="poker-admission-gate-") as root:
        check(args, Path(root))


if __name__ == "__main__":
    main()
