"""Public, unanimously confirmed setup for a private Testnet Poker table."""

from hashlib import sha256
import json
import re
from secrets import token_hex

from mesh import SEATS, encode, require
from testnet_chain import TestnetCheckpoint


SCHEMA = "4thgraph.poker-room/1"
RULES = {
    "game": "holdem",
    "path": "ordinary-funded-showdown-v1",
    "profile": "signed-rules-v1",
    "button": 0,
    "small_blind": 1_000,
    "big_blind": 2_000,
    "buy_in_per_seat": 10_000,
    "bond_per_seat": 250_000,
    "fee_reserve_per_seat": 0,
}
PAIRED_WINDOWS_PROFILE = "poker-406-table-v1-paired-windows"


def _terms(code, seats, height, block_hash, manifest_sha256, *, allow_viewers=False):
    require(isinstance(code, str) and re.fullmatch(r"[0-9a-f]{32}", code), "invalid room code")
    require(type(seats) is int and 2 <= seats <= SEATS, "invalid room seat count")
    require(isinstance(manifest_sha256, str) and re.fullmatch(r"[0-9a-f]{64}", manifest_sha256),
            "invalid Poker manifest SHA-256")
    require(type(allow_viewers) is bool, "viewer policy must be a boolean")
    terms = {
        "schema": SCHEMA,
        "room_code": code,
        "seat_order": list(range(seats)),
        "rules": RULES.copy(),
        "network": TestnetCheckpoint(height, block_hash).network(),
        "profile": PAIRED_WINDOWS_PROFILE,
        "poker_contract": {"contract": "4thgraph.poker", "version": 1, "manifest_sha256": manifest_sha256},
    }
    # Preserve the v1 encoding and digest for rooms closed to viewers.
    if allow_viewers:
        terms["allow_viewers"] = True
    return terms


def create_room(path, seats, checkpoint_height, checkpoint_hash, manifest_sha256, *, allow_viewers=False):
    terms = _terms(token_hex(16), seats, checkpoint_height, checkpoint_hash, manifest_sha256, allow_viewers=allow_viewers)
    with path.open("xb") as file:
        file.write(encode(terms) + b"\n")
    return terms


def read_room(path):
    return validate_room_terms(json.loads(path.read_bytes()))


def validate_room_terms(terms):
    try:
        seats = len(terms["seat_order"])
        checkpoint = terms["network"]["checkpoint"]
        expected = _terms(terms["room_code"], seats, checkpoint["height"], checkpoint["hash"],
                          terms["poker_contract"]["manifest_sha256"], allow_viewers=terms.get("allow_viewers", False))
    except (KeyError, TypeError) as error:
        raise ValueError("invalid room terms") from error
    require(encode(terms) == encode(expected), "unsupported room terms, network, rules or contract")
    return expected


def confirm_room(mesh, terms, contract, console):
    order = terms["seat_order"]
    require([invite["seat"] for invite in mesh.invites] == order and mesh.seat in order and
            set(mesh.peers) == set(order) - {mesh.seat}, "room requires every invited peer connection")
    require(contract.identity == terms["poker_contract"], "room Poker package identity mismatch")
    setup = {"terms": terms, "roster": mesh.public_roster()}
    commitment = sha256(encode(setup)).hexdigest()
    mesh.agree("room_terms", commitment)
    console.confirm_room(setup, commitment)
    mesh.agree("room_confirmation", commitment)
    return {"status": "room_confirmed", "commitment": commitment, **setup}
