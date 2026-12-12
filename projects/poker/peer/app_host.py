"""Player-local capabilities for the Poker and Poker Lobby WASM components."""

from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from typing import Callable

from fourthgraph.bsv.transaction import Outpoint, Transaction

from mesh import encode
from poker_v1 import Action, Move, PokerError, Table
from room import create_room


BODY_LIMIT = 16 * 1024


def local_http_server(dispatch, endpoint, *, viewer=None):
    """Serve the seat callback and an optional separate viewer callback on loopback."""
    host, port = endpoint
    if host != "127.0.0.1" or not 1 <= port <= 32767:
        raise ValueError("application callback must use 127.0.0.1:1–32767")
    routes = {"/seat": dispatch}
    if viewer is not None:
        routes["/viewer"] = viewer

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.connection.settimeout(5)
            try:
                size = int(self.headers.get("content-length", "0"))
                handler = routes.get(self.path)
                if handler is None or not 0 < size <= BODY_LIMIT:
                    raise ValueError("invalid seat-local request")
                request = json.loads(self.rfile.read(size))
            except (TimeoutError, ValueError):
                status, value = 400, {"error": {"code": "invalid_request", "message": "invalid seat-local request"}}
            else:
                status, value = handler(request)
            body = encode(value)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer if viewer is not None else HTTPServer
    return server(endpoint, Handler)


class AppRequestError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class HandCapability:
    table: Table
    seat: int
    selected_parent: Callable[[], Transaction]
    fee_parent: Callable[[Outpoint], Transaction]


def public_state(state):
    return {"hand_id": state.hand_id.hex(), "sequence": state.sequence, "street": state.street.name.lower(),
            "phase": state.phase.name.lower(), "seat": state.seat, "price": state.price,
            "wagers": list(state.wagers), "board": list(state.board)}


class SeatAppHost:
    """Translate an app request into existing local room or Poker operations."""

    def __init__(self, contract, invites: Path, *, receipt: Path | None = None,
                 hand: HandCapability | None = None, observed_room=None):
        self.contract = contract
        self.invites = invites
        self.receipt = receipt
        self.observed_room = observed_room
        self.bind_hand(hand)

    def bind_hand(self, hand):
        poker = self.contract.bind(hand.table) if hand is not None else None
        self.hand, self.poker = hand, poker

    def dispatch(self, request):
        try:
            if not isinstance(request, dict) or not isinstance(request.get("operation"), str):
                raise AppRequestError("invalid_request", "expected one application operation")
            match request["operation"]:
                case "create-invite":
                    return self._create_invite(request)
                case "room-status":
                    return self._room_status(request)
                case "legal-actions" | "build-candidate":
                    return self._poker(request)
                case _:
                    raise AppRequestError("invalid_request", "unsupported application operation")
        except PokerError as error:
            return 409, {"error": {"code": error.code.value, "message": str(error)}}
        except AppRequestError as error:
            status = {"room_absent": 404, "stale_outpoint": 409, "wrong_contract": 409,
                      "illegal_action": 409}.get(error.code, 400)
            return status, {"error": {"code": error.code, "message": str(error)}}
        except ValueError:
            return 400, {"error": {"code": "invalid_request", "message": "invalid application fields"}}

    def _require_package(self, digest):
        if digest != self.contract.manifest_sha256:
            raise AppRequestError("wrong_contract", "request does not name the approved Poker contract")

    def _create_invite(self, request):
        base = {"operation", "seats", "checkpoint_height", "checkpoint_hash", "manifest_sha256"}
        allow_viewers = request.get("allow_viewers", False)
        if request.keys() - {"allow_viewers"} != base or type(allow_viewers) is not bool:
            raise AppRequestError("invalid_request", "invalid invitation fields")
        self._require_package(request["manifest_sha256"])
        self.invites.mkdir(mode=0o700, parents=True, exist_ok=True)
        with TemporaryDirectory(dir=self.invites) as work:
            temporary = Path(work) / "room.json"
            terms = create_room(temporary, request["seats"], request["checkpoint_height"],
                                request["checkpoint_hash"], request["manifest_sha256"], allow_viewers=allow_viewers)
            (self.invites / f"{terms['room_code']}.json").hardlink_to(temporary)
        return 200, {"status": "invitation_created", "terms": terms}

    def _room_status(self, request):
        if request.keys() != {"operation", "room_commitment"}:
            raise AppRequestError("invalid_request", "invalid room status fields")
        if self.observed_room is not None:
            result = self.observed_room()
        else:
            result = json.loads(self.receipt.read_bytes()) if self.receipt is not None and self.receipt.is_file() else None
        if not isinstance(result, dict) or result.get("commitment") != request["room_commitment"]:
            raise AppRequestError("room_absent", "the room commitment has no local confirmation receipt")
        terms = result.get("terms")
        if not isinstance(terms, dict) or terms.get("poker_contract") != self.contract.identity:
            raise AppRequestError("wrong_contract", "room confirmation names a different Poker contract")
        return 200, result

    def _poker(self, request):
        action = request["operation"] == "build-candidate"
        fields = {"operation", "manifest_sha256", "outpoint"}
        if action:
            fields.update(("move", "total_sats"))
        if request.keys() != fields or (action and (request["move"] != "raise_to" or
                                                    type(request["total_sats"]) is not int)):
            raise AppRequestError("invalid_request", "invalid Poker operation fields")
        self._require_package(request["manifest_sha256"])
        selected = request["outpoint"]
        if not isinstance(selected, str) or not re.fullmatch(r"[0-9a-f]{64}:0", selected):
            raise AppRequestError("invalid_request", "invalid game outpoint")
        if self.hand is None:
            raise AppRequestError("stale_outpoint", "no current hand at this seat")
        point = Outpoint(bytes.fromhex(selected[:64])[::-1], 0)
        game = self.poker.observe(self.hand.selected_parent(), point)
        if action:
            if game.state.seat != self.hand.seat:
                raise AppRequestError("illegal_action", "another seat owns the current move")
            candidate = self.poker.build_candidate(
                game, point, Action(Move.RAISE_TO, self.hand.seat, request["total_sats"]), self.hand.fee_parent(point),
            )
            view = {"unsigned_tx": candidate.unsigned.hex(), "successor": public_state(candidate.successor),
                    "signing": [{"input_index": item.input_index, "role": item.role, "sighash": item.sighash,
                                 "seat": item.seat, "outpoint": item.outpoint.text()} for item in candidate.signing]}
        else:
            legal = self.poker.legal_actions(game, point)
            view = {"state": public_state(game.state), "seat": legal.seat, "moves": [move.value for move in legal.moves],
                    "raise_to": list(legal.raise_to) if legal.raise_to else None, "reveal_slots": list(legal.reveal_slots)}
        return 200, {**request, "view": view}
