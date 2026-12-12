"""Run both Poker WASI components through the actual MOSAIC HTTP host."""

import argparse
from contextlib import contextmanager
from errno import EADDRINUSE
from hashlib import sha256
from http.client import HTTPResponse
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import json
from pathlib import Path
from shutil import copyfile
import subprocess
from threading import Thread
from types import SimpleNamespace

from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction

from funded import PROJECT, compile_forth, compiler_inputs, payee, showdown_defaults
from app_host import HandCapability, SeatAppHost, public_state
from check_room import check_room
from mesh import encode
from poker_v1 import Action, Move, Opening, PokerContractV1, Table, board_slots
from room import read_room


BODY_LIMIT = 16 * 1024
HOST_PATH = "/seat"
PUBLIC_KEYS = (
    "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798",
    "02c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5",
)


@contextmanager
def seat_http(adapter, calls):
    class SeatRequest(BaseHTTPRequestHandler):
        def do_POST(self):
            size = int(self.headers.get("content-length", "-1"))
            if self.path != HOST_PATH or not 0 < size <= BODY_LIMIT:
                self.send_error(400)
                return
            request = json.loads(self.rfile.read(size))
            calls.append(request)
            status, response = adapter.dispatch(request)
            body = encode(response)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    for port in range(19400, 19500):
        try:
            server = HTTPServer(("127.0.0.1", port), SeatRequest)
            break
        except OSError as error:
            if error.errno != EADDRINUSE:
                raise
    else:
        raise RuntimeError("no local port available for the MOSAIC capability")
    worker = Thread(target=server.serve_forever)
    worker.start()
    try:
        yield f"127.0.0.1:{port}"
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


def invoke(host, root, component, endpoint, request):
    wire = encode(request)
    head = (f"POST {HOST_PATH} HTTP/1.1\r\nHost: {endpoint}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(wire)}\r\nConnection: close\r\n\r\n")
    result = subprocess.run([host, "--root", root, "--component", f"/{component}",
                             "--target", f"http://{endpoint}{HOST_PATH}"],
                            input=head.encode("ascii") + wire, capture_output=True, timeout=30, check=False)
    if result.returncode:
        raise RuntimeError(f"MOSAIC {component}: {result.stderr.decode(errors='replace')}")
    connection = SimpleNamespace(makefile=lambda *_: BytesIO(result.stdout))
    response = HTTPResponse(connection)
    response.begin()
    return response.status, json.loads(response.read())


def preflop(contract):
    hand_id = b"\x2a" * 32
    keys = tuple(bytes.fromhex(key) for key in PUBLIC_KEYS)
    payees = tuple(map(payee, PUBLIC_KEYS))
    table = Table(
        hand_id, b"d" * 32, b"t" * 32, keys, tuple(b"\x02" + bytes([card]) * 32 for card in range(52)),
        tuple(Opening(slot, bytes(66)) for slot in sum(board_slots(2), ())),
        tuple(Opening(slot, bytes(66), slot // 2) for slot in range(4)), payees,
        b"\x51", b"", b"\x51", b"\x51", b"\x51", b"\x51", b"\x51",
        (b"\x51",) * 2, (b"\x51",) * 2, (b"\x51",) * 8, flop_repetitions=128,
    )
    # The opening action never reaches board proof branches. Populate their
    # unused fixture-only Script bindings with the required widths.
    widths = {"reveal-context": 32, "reveal-key": 33, "reveal-key-x": 32, "reveal-key-y": 32,
              "reveal-c1": 33, "reveal-c1-x": 32, "reveal-c1-y": 32, "reveal-c2-x": 32, "reveal-c2-y": 32,
              "reveal-board-contexts": 192, "reveal-board-keys": 198, "reveal-board-keys-xy": 384,
              "reveal-card-points": 3328, "flop-template-hash": 32, "flop-deck": 32, "flop-contexts": 576,
              "flop-cipher-points": 483, "flop-output-description-hash": 32, "flop-shard-index": 1,
              "turn-proof-descriptions": 64, "turn-lane": 1}
    bindings = {**compiler_inputs(tuple({"identity_key": key} for key in PUBLIC_KEYS)),
                **showdown_defaults(payees), **{key: bytes(width) for key, width in widths.items()},
                "preflop-state": contract.initial_state(hand_id), "flop-shard-width": b"\x03"}
    lock = compile_forth("4thg", PROJECT / "forth/paired-windows-lock.fth", "preflop-rebet-lock", bindings,
                         optimize=True)
    parent = Transaction((Input(b"\x01" * 32, 0),), (Output(520_000, lock),))
    fee = Transaction((Input(b"\x02" * 32, 0),), (Output(4_000, payees[0]),))
    return contract.bind(table), parent, fee


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for parameter in ("output", "mosaic", "poker_component", "lobby_component", "package", "crypto"):
        parser.add_argument(parameter, type=Path)
    parser.add_argument("--room-seats", type=int, choices=range(2, 7), default=2)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    mount = args.output / "mount"
    mount.mkdir()
    copyfile(args.poker_component, mount / "poker-app.wasm")
    copyfile(args.lobby_component, mount / "poker-lobby-app.wasm")
    digest = sha256((args.package / "manifest.json").read_bytes()).hexdigest()
    contract = PokerContractV1(args.package, 2, manifest_sha256=digest)
    contract.require_paired_windows()
    poker, parent, fee = preflop(contract)
    point = Outpoint(parent.txid_wire(), 0)
    direct = poker.observe(parent, point)
    direct_legal = poker.legal_actions(direct, point)
    direct_raise = poker.build_candidate(direct, point, Action(Move.RAISE_TO, 0, 5873), fee)
    peers = args.output / "peers"
    receipt = peers / "terminal-0/seat-0/room-ready.json"
    invites = args.output / "invites"
    adapter = SeatAppHost(contract, invites, receipt=receipt,
                          hand=HandCapability(poker.table, 0, lambda: parent, lambda _: fee))
    calls = []

    with seat_http(adapter, calls) as endpoint:
        def invoke_app(component, request):
            return invoke(args.mosaic, mount, component, endpoint, request)

        lobby_app = "poker-lobby-app.wasm"
        poker_app = "poker-app.wasm"
        invite = {"operation": "create-invite", "seats": args.room_seats, "checkpoint_height": 1_800_000,
                  "checkpoint_hash": "01" * 32, "manifest_sha256": digest}
        status, created = invoke_app(lobby_app, invite)
        assert status == 200 and created["status"] == "invitation_created", (status, created)
        room_file = invites / f"{created['terms']['room_code']}.json"
        assert read_room(room_file) == created["terms"] and calls == [invite]
        status, _ = invoke_app(lobby_app, {**invite, "unexpected": "synthetic"})
        assert status == 400 and calls == [invite]

        check_room(peers, args.room_seats, args.crypto, args.package, digest, "confirmed", invitation=room_file)
        confirmation = json.loads(receipt.read_bytes())
        room_status = {"operation": "room-status", "room_commitment": confirmation["commitment"]}
        status, result = invoke_app(lobby_app, room_status)
        assert status == 200 and result == {"status": "room_confirmed", "commitment": confirmation["commitment"],
                                           "seat_count": args.room_seats, "funding_authorized": False}, (status, result)
        print(f"Poker Lobby component: created room plan, all {args.room_seats} terminals confirmed, app read public receipt")

        query = {"operation": "legal-actions", "manifest_sha256": digest, "outpoint": point.text()}
        status, legal = invoke_app(poker_app, query)
        assert status == 200 and legal["view"]["state"] == public_state(direct.state), (status, legal)
        assert legal["view"]["moves"] == [move.value for move in direct_legal.moves]
        assert legal["view"]["raise_to"] == list(direct_legal.raise_to)
        raise_request = {**query, "operation": "build-candidate", "move": "raise_to", "total_sats": 5873}
        status, result = invoke_app(poker_app, raise_request)
        assert status == 200, (status, result)
        view = result["view"]
        assert bytes.fromhex(view["unsigned_tx"]) == direct_raise.unsigned
        assert view["successor"] == public_state(direct_raise.successor)
        assert [(item["role"], item["sighash"], item["outpoint"]) for item in view["signing"]] == [
            (item.role, item.sighash, item.outpoint.text()) for item in direct_raise.signing
        ]
        for request, code in (({**raise_request, "total_sats": 1}, "illegal_action"),
                              ({**query, "outpoint": f"{'ab' * 32}:0"}, "stale_outpoint"),
                              ({**query, "manifest_sha256": "01" * 32}, "wrong_contract")):
            status, rejected = invoke_app(poker_app, request)
            assert 400 <= status < 600 and rejected["error"]["code"] == code, (status, rejected)
        assert invoke_app(poker_app, query) == (200, legal)
        print(f"Poker component: Forth matched legal actions and {len(direct_raise.unsigned)} candidate bytes, "
              "successor and signing roles; invalid requests left the selected outpoint unchanged")


if __name__ == "__main__":
    main()
