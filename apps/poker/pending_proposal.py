"""Compare a reviewed two-seat proposal on one pending stdio Player."""

from contextlib import contextmanager
from hashlib import sha256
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
    return hash_text(pins["call_profile_sha256"])


def copy_record(source, local):
    with source.open("rb") as stream:
        data = stream.read(8193)
    require(len(data) <= 8192, "oversized matchmaking record")
    local.write_bytes(data)
    return decode(data)


@contextmanager
def pending_player(host, components, inspector, prepared, *, seat, mailbox, action_key,
                   roster_digest, table, commitment):
    """Caller supplies independent local expectations and immutable components."""
    seat_number(seat)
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
            yield app
