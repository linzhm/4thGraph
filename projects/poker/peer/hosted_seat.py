"""Connect the two Plan 9 applications to one live local fixture seat."""

from hashlib import sha256
from threading import Event, Lock, Thread

from app_host import HandCapability, SeatAppHost, local_http_server
from mesh import TIMEOUT
from poker_v1 import Phase


class HostedSeat:
    def __init__(self, contract, directory, endpoint, seat):
        self.contract = contract
        self.seat = seat
        self.receipt = None
        self.viewer_snapshot = None
        self.requested = Event()
        self.raise_ready = Event()
        self.raise_choice = None
        self.lock = Lock()
        self.app = SeatAppHost(contract, directory / "app-invites", observed_room=lambda: self.receipt)
        self.server = local_http_server(self.dispatch, endpoint, viewer=self.view_table)
        self.worker = Thread(target=lambda: self.server.serve_forever(poll_interval=0.05))

    def __enter__(self):
        self.worker.start()
        return self

    def __exit__(self, *_):
        with self.lock:
            self.receipt = None
            self.viewer_snapshot = None
            self.app.bind_hand(None)
        self.server.shutdown()
        self.worker.join()
        self.server.server_close()

    def dispatch(self, request):
        with self.lock:
            if isinstance(request, dict) and request.get("operation") == "submit-raise":
                return self.submit_raise(request)
            if isinstance(request, dict) and request.get("operation") == "continue-room":
                if request.keys() != {"operation", "room_commitment", "manifest_sha256"}:
                    return 400, {"error": {"code": "invalid_request", "message": "invalid continuation fields"}}
                if request["manifest_sha256"] != self.contract.manifest_sha256:
                    return 409, {"error": {"code": "wrong_contract", "message": "different Poker contract"}}
                if self.receipt is None or self.receipt["commitment"] != request["room_commitment"]:
                    return 404, {"error": {"code": "room_absent", "message": "no matching live confirmed room"}}
                self.requested.set()
                return 200, {**request, "view": {"status": "continuing", "backend": "fixture"}}
            return self.app.dispatch(request)

    def view_table(self, request):
        if (not isinstance(request, dict) or request.keys() != {"operation", "room_commitment"}
                or request["operation"] != "view-table"):
            return 400, {"error": {"code": "invalid_request", "message": "expected a table view request"}}
        with self.lock:
            receipt, snapshot = self.receipt, self.viewer_snapshot
        if receipt is None or receipt["commitment"] != request["room_commitment"]:
            return 404, {"error": {"code": "room_absent", "message": "no matching live room"}}
        if not receipt["terms"].get("allow_viewers", False):
            return 403, {"error": {"code": "viewer_disabled", "message": "this room is closed to viewers"}}
        if snapshot is None:
            return 404, {"error": {"code": "table_not_ready", "message": "the public table is not ready"}}
        return 200, {**request, "view": snapshot}

    def submit_raise(self, request):
        if request.keys() != {"operation", "manifest_sha256", "outpoint", "total_sats", "candidate_sha256"}:
            return 400, {"error": {"code": "invalid_request", "message": "invalid raise fields"}}
        preview = {key: request[key] for key in ("manifest_sha256", "outpoint", "total_sats")}
        status, result = self.app.dispatch({**preview, "operation": "build-candidate", "move": "raise_to"})
        if status != 200:
            return status, result
        state = result["view"]["successor"]
        digest = sha256(bytes.fromhex(result["view"]["unsigned_tx"])).hexdigest()
        choice = request["outpoint"], request["total_sats"]
        if state["sequence"] != 1 or digest != request["candidate_sha256"] or self.raise_choice not in (None, choice):
            return 409, {"error": {"code": "illegal_action", "message": "opening raise does not match the preview"}}
        self.raise_choice = choice
        self.raise_ready.set()
        return 200, {**request, "view": {"status": "accepted", "backend": "fixture"}}

    def confirm(self, receipt, on_wait):
        with self.lock:
            self.receipt = receipt
        on_wait()
        if not self.requested.wait(TIMEOUT):
            raise TimeoutError("Poker App did not continue this live room")

    def observe(self, table, game, fee_parent):
        capability = HandCapability(table, self.seat, lambda: game.transaction, fee_parent)
        with self.lock:
            if self.app.hand is None or self.app.hand.table is not table:
                self.app.bind_hand(capability)
            else:
                self.app.hand = capability
            if self.receipt is not None and self.receipt["terms"].get("allow_viewers", False):
                state = game.state
                self.viewer_snapshot = {
                    "seat_count": len(state.wagers), "sequence": state.sequence,
                    "street": state.street.name.lower(), "board": list(state.board),
                    "seat_to_act": None if state.phase is Phase.WAITING else state.seat,
                    "price": state.price, "wagers": list(state.wagers),
                }

    def opening_move(self, game):
        if not self.raise_ready.wait(TIMEOUT):
            raise TimeoutError("Poker App did not submit this opening raise")
        with self.lock:
            point, total = self.raise_choice
            if point != game.outpoint.text():
                raise ValueError("Poker App raise refers to a different outpoint")
            return "raise_to", total
