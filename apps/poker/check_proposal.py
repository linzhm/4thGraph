"""Fresh loopback matchmaking and local v2 comparison. No admission or funding."""

import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
from secrets import token_hex
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from check_room_mailbox import PokerContractV1, create_invite, messagebox, run
from pending_proposal import pending_player, selection
import room_lobby


def public_key():
    key = ec.generate_private_key(ec.SECP256K1()).public_key()
    return key.public_bytes(Encoding.X962, PublicFormat.CompressedPoint).hex()


def check(args, root):
    manifest = sha256((args.package / "manifest.json").read_bytes()).hexdigest()
    contract = PokerContractV1(args.package, 2, manifest_sha256=manifest)
    contract.require_paired_windows()
    room = create_invite(SimpleNamespace(output=root / "room-app", host=args.host,
                                         components=args.left, allow_viewers=False), contract)
    terms = json.loads(room.read_bytes())
    keys = [public_key(), public_key()]
    table = dict(table_id=token_hex(32), manifest_sha256=manifest,
                 call_profile_sha256=selection(args.inspector, args.left),
                 small_blind_sats=terms["rules"]["small_blind"],
                 big_blind_sats=terms["rules"]["big_blind"], action_keys=keys)
    encoded = json.dumps(table, separators=(",", ":")).encode()
    commitment = sha256(b"4thgraph.poker-room/2\0" + encoded).hexdigest()
    identities = {name: run([args.helper, "init", root / name])["identity"]
                  for name in ("server", "creator", "left", "right")}
    players = ["--players", identities["left"], identities["right"]]
    organizer = ["--organizer", identities["creator"]]
    prepared = [root / f"proposal-{seat}.json" for seat in range(2)]
    names = ("left", "right")
    with messagebox(args.server, root, root / "server/master.key") as origin:
        def invoke(actor, *rest):
            return run([sys.executable, room_lobby.__file__, "--mailbox-helper", args.helper,
                        "--signer", args.signer, "--origin", origin, "--service-key",
                        identities["server"], "--state", root / actor, *rest])

        invoke("creator", "invite", "--room", room, *players)
        for seat, name in enumerate(names):
            invoke(name, "join", *organizer, "--room-code", terms["room_code"], "--seat", str(seat),
                   "--peer-reference", token_hex(32), "--output", prepared[seat],
                   "--manifest-sha256", manifest)
        invoke("creator", "publish-roster", "--room", room, *players)
        reviews = [invoke(name, "review", *organizer, "--prepared", path)
                   for name, path in zip(names, prepared, strict=True)]
        tests = TestCase()
        tests.assertEqual(reviews[0]["roster_sha256"], reviews[1]["roster_sha256"])
        for seat, name in enumerate(names):
            invoke(name, "confirm", *organizer, "--prepared", prepared[seat],
                   "--digest", reviews[seat]["roster_sha256"])

    def open_player(seat, **changes):
        inputs = dict(seat=seat, mailbox=identities[names[seat]], action_key=keys[seat],
                      roster_digest=reviews[seat]["roster_sha256"], table=table, commitment=commitment)
        return pending_player(args.host, (args.left, args.right)[seat], args.inspector,
                              prepared[seat], **(inputs | changes))

    with ExitStack() as stack:
        apps = [stack.enter_context(open_player(i)) for i in range(2)]
        tests.assertNotEqual(apps[0].app.process.pid, apps[1].app.process.pid)
        # Compare bytes locally. No peer transport or call authorization.
        for seat in range(2):
            caller, receiver = apps[seat], apps[1 - seat]
            raw = caller.propose(peer_action_key=keys[1 - seat])
            receiver.compare_incoming(raw, peer_action_key=keys[seat])
            with tests.assertRaisesRegex(ValueError, "different expected peer action key"):
                receiver.compare_incoming(raw, peer_action_key=keys[1 - seat])
            for bad in (raw[:-1], raw + b"\\0", raw[:-1] + bytes([1 - seat]),
                        raw[:-2] + bytes([raw[-2] ^ 1, seat])):
                with tests.assertRaisesRegex(ValueError, "different incoming call request"):
                    receiver.compare_incoming(bad, peer_action_key=keys[seat])
        print("Both caller directions matched. Rejected wrong peer key, length, seat and table.")
    if args.call_only:
        return

    for error, change in [
        ("different local action key", dict(table=dict(table, action_keys=keys[::-1]))),
        ("different reviewed roster", dict(roster_digest="0" * 64)),
        ("different local mailbox", dict(mailbox=identities["right"])),
        ("different rules manifest", dict(table=dict(table, manifest_sha256="0" * 64))),
        ("different blinds", dict(table=dict(table, small_blind_sats=0))),
        ("different Profile", dict(table=dict(table, call_profile_sha256="0" * 64))),
        ("different table commitment", dict(table=dict(table, table_id=token_hex(32)))),
    ]:
        with tests.assertRaisesRegex(ValueError, error), open_player(0, **change):
            tests.fail("unexpected match")
        print("Rejected", error)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("server", "helper", "signer", "host", "left", "right", "package", "inspector"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--call-only", action="store_true", help="skip separate roster mismatch tests")
    with TemporaryDirectory() as directory:
        check(parser.parse_args(), Path(directory))
