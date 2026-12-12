"""Run the Lobby app and two independent lobby clients with a real local MessageBox."""

import argparse
from contextlib import ExitStack, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
from select import select
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from check_plan9 import PokerContractV1, create_invite
from plan9_poker import Poker9P


def run(argv, *, reject=None):
    result = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    if reject is not None:
        assert result.returncode != 0 and reject in result.stderr, result.stderr
        return
    if result.returncode:
        raise RuntimeError(result.stderr.strip())
    return json.loads(result.stdout)


@contextmanager
def messagebox(server, root, synthetic_key):
    identity = root / "server.hex"
    fd = os.open(identity, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as file:
        file.write(synthetic_key.read_bytes().hex())
    config = root / "messagebox.json"
    config.write_text(json.dumps({"bind": "127.0.0.1:0", "dataDir": str(root / "mail"),
                                  "identityKeyFile": str(identity), "freeBoxes": ["inbox"],
                                  "corsMode": "disabled", "enableWebSockets": False}))
    with subprocess.Popen([server, config], env={"ENABLE_FIREBASE": "false"}, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as process:
        try:
            assert select([process.stdout], [], [], 20)[0], "MessageBox ready timeout"
            ready = json.loads(process.stdout.readline())
            address = ready["address"]
            assert ready["status"] == "ready" and address.startswith("127.0.0.1:")
            yield f"http://{address}"
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
                    raise


def check(args, root):
    package = args.package
    manifest = sha256((package / "manifest.json").read_bytes()).hexdigest()
    contract = PokerContractV1(package, 2, manifest_sha256=manifest)
    contract.require_paired_windows()
    room = create_invite(SimpleNamespace(output=root / "room-app", host=args.host,
                                         components=args.components, allow_viewers=False), contract)
    room_code = json.loads(room.read_bytes())["room_code"]
    states = {name: root / name for name in ("server", "creator", "seat0", "seat1")}
    identities = {name: run([args.helper, "init", state])["identity"] for name, state in states.items()}
    ref = [sha256(f"synthetic rendezvous reference for {identities[seat]}".encode()).hexdigest()
           for seat in ("seat0", "seat1")]
    players = ["--players", identities["seat0"], identities["seat1"]]
    organizer = ["--organizer", identities["creator"]]
    prepared = [root / f"proposal-{seat}.json" for seat in range(2)]
    lobby = Path(__file__).with_name("room_lobby.py")

    with messagebox(args.server, root, states["server"] / "master.key") as origin:
        def invoke(actor, *rest, reject=None):
            return run([sys.executable, lobby, "--mailbox-helper", args.helper, "--signer", args.signer,
                        "--origin", origin, "--service-key", identities["server"], "--state", states[actor],
                        *rest], reject=reject)

        invoke("creator", "invite", "--room", room, *players)
        print("Lobby WASM created a plan and its creator invited both seats through MessageBox", flush=True)
        invoke("seat0", "publish-roster", "--room", room, *players, reject="no completed local invitation")
        invoke("creator", "publish-roster", "--room", room, *players,
               reject="expected one authenticated registration per seat")
        for seat in range(2):
            common = ("join", *organizer, "--room-code", room_code, "--seat", str(seat),
                      "--peer-reference", ref[seat], "--output", prepared[seat])
            if seat == 0:
                invoke("seat0", *common, "--manifest-sha256", "0" * 64,
                       reject="invitation names a different room or contract")
                assert not prepared[0].exists(), "wrong contract produced a local preparation record"
            invoke(f"seat{seat}", *common, "--manifest-sha256", manifest)
        invoke("creator", "publish-roster", "--room", room, *players)
        for seat in range(2):
            assert prepared[seat].is_file()
        reviews = [invoke(f"seat{seat}", "review", *organizer, "--prepared", prepared[seat]) for seat in range(2)]
        roster_digest = reviews[0]["roster_sha256"]
        assert roster_digest == reviews[1]["roster_sha256"]
        expected_roster = [{"seat": seat, "mailbox": identities[f"seat{seat}"], "peer_reference": ref[seat]}
                           for seat in range(2)]
        assert all(result["roster"] == expected_roster for result in reviews)
        confirmations = []
        for seat in range(2):
            common = ("confirm", *organizer, "--prepared", prepared[seat], "--digest")
            if seat == 1:
                invoke("seat1", *common, "0" * 64,
                       reject="prospective roster differs from the independently reviewed digest")
                assert not prepared[1].with_suffix(".match.json").exists()
            result = invoke(f"seat{seat}", *common, roster_digest)
            assert result["roster_sha256"] == roster_digest
            confirmations.append(result)

    for seat, result in enumerate(confirmations):
        assert result["status"] == "match_confirmed" and result["roster"] == expected_roster
        assert json.loads(prepared[seat].with_suffix(".match.json").read_bytes()) == result
    if args.web_port is not None:
        # Keep only this process's temporary preparation available to the
        # trusted launcher. No mailbox signer or keys enter the web namespace.
        subprocess.run([args.host, "--root", args.components, "--target", "http://127.0.0.1:1/seat",
                        "--lobby-entry", "--lobby-create", "--lobby-match", prepared[0],
                        "--web", str(args.web_port)], check=True)
        return {"demo_stopped": True}
    # No mailbox or seat callback is running. Each ordinary stdio launcher
    # receives just the two records approved for its own seat.
    receipts = []
    with ExitStack() as stack:
        clients = []
        for seat, local in enumerate(prepared):
            launcher = Poker9P(args.host, args.components, "http://127.0.0.1:1/seat")
            launcher.command.extend(["--lobby-entry", "--lobby-match", str(local)])
            app = stack.enter_context(launcher)
            clients.append(app)
            joined = app.request("poker-lobby", {"operation": "join"})
            assert set(joined) == {"table", "registered", "entry"}, joined
            assert joined["registered"] == 2
            expected = {"status": "awaiting_authenticated_peers", "table": joined["table"],
                        "small_blind": 1000, "big_blind": 2000, "buy_in_per_seat": 10000,
                        "self_seat": seat, "seat_count": 2, "seated": False, "funding_authorized": False}
            assert joined["entry"] == expected
            receipts.append(expected)
        for app in clients:
            assert app.request("poker-lobby", {"operation": "detach"}) == {"detached": True}
            assert app.request("poker-lobby", {"operation": "list"})["error"]["code"] == "lobby_detached"
        for app, expected in zip(clients, receipts, strict=True):
            assert app.request("poker", {"operation": "entry-status"}) == expected
    assert receipts[0]["table"] == receipts[1]["table"]
    return {"pending_poker_entries": len(receipts), "room_code": room_code,
            "roster_sha256": roster_digest, "confirmed_seats": 2, "messagebox_stopped": True,
            "lobbies_detached": True}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("server", "helper", "signer", "host", "components", "package"):
        parser.add_argument(argument, type=lambda value: Path(value).resolve(strict=True))
    parser.add_argument("--web-port", type=int, help="open the local application listener after matchmaking")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="poker-lobby-mailbox-") as output:
        result = check(args, Path(output))
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
