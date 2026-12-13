"""Compare a reviewed two-seat proposal on one pending stdio Player."""

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from mesh import require
from plan9_poker import Poker9P
from room_lobby import decode, digest, hash_text, plan, players, pubkey, seat_number


def selection(inspector, components):
    result = subprocess.run([inspector, "inspect-poker-selection", components],
                            stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=30)
    pins = decode(result.stdout)
    require(pins["outcome"] == "local-selection-only", "expected local selection")
    guest = sha256((components / "poker-app.wasm").read_bytes()).hexdigest()
    require(pins["guest_sha256"] == guest, "different Poker component")
    app = (components / "app.txt").read_bytes()
    require(b"operation=prepare-call-v2" in app.splitlines() and
            sha256(app).hexdigest() == pins["app_sha256"], "different Poker operation")
    call = (components / "call.txt").read_bytes()
    require(b"request=4thgraph.poker-call/1" in call.splitlines() and
            sha256(call).hexdigest() == pins["call_profile_sha256"], "different request codec")
    return hash_text(pins["call_profile_sha256"])


def copy_record(source, local):
    with source.open("rb") as stream:
        data = stream.read(8193)
    require(len(data) <= 8192, "oversized matchmaking record")
    local.write_bytes(data)
    return decode(data)


@dataclass(frozen=True, repr=False)
class PendingPlayer:
    """Scoped to one private Launcher. No authentication or signing authority."""

    app: Poker9P
    seat: int
    table_json: bytes
    commitment: str

    def _request(self, initiator, peer_action_key):
        table = decode(self.table_json)
        require(table["action_keys"][1 - self.seat] == peer_action_key,
                "different expected peer action key")
        reply = self.app.request("poker", {"operation": "prepare-call-v2", "table": table,
                                           "initiator_seat": initiator})
        expected = b"4thgraph.poker-call/1\0" + bytes.fromhex(self.commitment) + bytes([initiator])
        require(reply == {"request_hex": expected.hex(), "request_sha256": sha256(expected).hexdigest()},
                "different local call request")
        return bytes.fromhex(reply["request_hex"])

    def propose(self, *, peer_action_key):
        return self._request(self.seat, peer_action_key)

    def compare_incoming(self, request, *, peer_action_key):
        require(type(request) is bytes and request == self._request(1 - self.seat, peer_action_key),
                "different incoming call request")


@contextmanager
def pending_player(host, components, inspector, prepared, *, seat, mailbox, action_key,
                   roster_digest, table, commitment):
    """Caller supplies independent local expectations and immutable components."""
    seat_number(seat)
    table_json = json.dumps(table, allow_nan=False).encode()
    table = decode(table_json)
    with TemporaryDirectory() as root:
        # Give the Launcher exactly the bytes compared here, including the
        # confirmation. The Lobby guest verifies the roster digest and terms.
        local = Path(root) / "seat.json"
        record = copy_record(prepared, local)
        match = copy_record(prepared.with_suffix(".match.json"), local.with_suffix(".match.json"))
        require(match["roster_sha256"] == hash_text(roster_digest), "different reviewed roster")
        require(seat_number(record["seat"]) == seat, "different local seat")
        require(players(record["players"])[seat] == pubkey(mailbox), "different local mailbox")
        terms = plan(record["terms"])
        rules = terms["rules"]
        require(table["manifest_sha256"] == terms["poker_contract"]["manifest_sha256"],
                "different rules manifest")
        require(table["small_blind_sats"] == rules["small_blind"] and
                table["big_blind_sats"] == rules["big_blind"], "different blinds")
        require(table["action_keys"][seat] == action_key, "different local action key")
        require(selection(inspector, components) == table["call_profile_sha256"], "different Profile")
        listing = digest([record["organizer"], terms["room_code"]])[:32] + "-1"
        expected = {"status": "awaiting_authenticated_peers", "table": listing,
                    "seat_count": 2, "self_seat": seat, "seated": False, "funding_authorized": False,
                    **{field: rules[field] for field in ("small_blind", "big_blind", "buy_in_per_seat")}}
        launcher = Poker9P(host, components, "http://127.0.0.1:1/seat")
        launcher.command.extend(["--lobby-entry", "--lobby-match", str(local)])
        with launcher as app:
            joined = app.request("poker-lobby", {"operation": "join"})
            require(joined == {"registered": 2, "table": listing, "entry": expected},
                    "unexpected handoff")
            require(app.request("poker-lobby", {"operation": "detach"}) == {"detached": True},
                    "Lobby still attached")
            reply = app.request("poker", {"operation": "commit-table-v2", "table": table})
            require(reply == {"schema": "4thgraph.poker-room/2", "commitment": hash_text(commitment)},
                    "different table commitment")
            require(app.request("poker", {"operation": "entry-status"}) == expected, "entry changed")
            yield PendingPlayer(app, seat, table_json, commitment)
