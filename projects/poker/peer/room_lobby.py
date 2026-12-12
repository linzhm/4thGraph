#!/usr/bin/env python3
"""Two-seat development matchmaking over a local MessageBox driver helper."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from mesh import encode, require
from room import read_room, validate_room_terms


def checked(value, pattern, label):
    require(isinstance(value, str) and re.fullmatch(pattern, value), f"invalid {label}")
    return value


def pubkey(value):
    return checked(value, r"0[23][0-9a-f]{64}", "mailbox public key")


def hash_text(value):
    return checked(value, r"[0-9a-f]{64}", "SHA-256 digest")


def digest(value):
    return sha256(encode(value)).hexdigest()


def message_id(sender, recipient, body):
    return digest({"sender": sender, "recipient": recipient, "body": body})


def exact(value, fields, label):
    require(isinstance(value, dict) and value.keys() == set(fields.split()), f"invalid {label} fields")
    return value


def decode(raw):
    def unique(pairs):
        values = dict(pairs)
        require(len(values) == len(pairs), "duplicate JSON field")
        return values

    return json.loads(raw, object_pairs_hook=unique)


def plan(terms):
    terms = validate_room_terms(terms)
    require(terms["seat_order"] == [0, 1], "development lobby requires exactly two seats")
    return terms


def players(value):
    require(isinstance(value, list) and len(value) == 2, "expected two ordered mailbox players")
    first, second = map(pubkey, value)
    require(first != second, "mailbox players must be distinct")
    return [first, second]


def seat_number(value):
    require(type(value) is int and value in (0, 1), "invalid lobby seat")
    return value


def save_new(path, value):
    with TemporaryDirectory(dir=path.parent) as work:
        temporary = Path(work) / "record.json"
        temporary.write_bytes(encode(value) + b"\n")
        path.hardlink_to(temporary)


class Mailbox:
    def __init__(self, args):
        origin = checked(args.origin, r"http://127\.0\.0\.1:[1-9][0-9]{0,4}", "loopback origin")
        require(int(origin.rsplit(":", 1)[1]) <= 65535, "invalid loopback port")
        service = pubkey(args.service_key)
        self.helper = str(args.mailbox_helper.resolve())
        self.request_args = ["request", args.state, args.signer.resolve(), origin, service]
        self.identity = pubkey(self.call(["identity", args.state])["identity"])

    def call(self, args, request=None):
        label = "identity" if request is None else request["op"]
        try:
            result = subprocess.run([self.helper, *args], input=b"" if request is None else encode(request),
                                    capture_output=True, env={}, timeout=25, check=False)
        except subprocess.TimeoutExpired as error:
            raise ValueError(f"mailbox {label} timed out; no automatic retry") from error
        require(result.returncode == 0, f"mailbox {label} failed; no automatic retry")
        response = decode(result.stdout)
        require(isinstance(response, dict), f"invalid mailbox {label} response")
        return response

    def request(self, op, **fields):
        response = self.call(self.request_args, {"op": op, **fields})
        require(response.get("status") == "success", f"mailbox {op} did not confirm success; no automatic retry")
        return response

    def send(self, recipient, message):
        body = encode(message).decode()
        identifier = message_id(self.identity, recipient, body)
        response = self.request("send", recipient=recipient, message_id=identifier, body=body)
        require(response.get("results") == [{"recipient": recipient, "messageId": identifier}],
                "mailbox send returned a different receipt; no automatic retry")

    def select(self, kind, code, senders):
        response = self.request("list")
        messages = response.get("messages")
        require(isinstance(messages, list) and response.get("hasMore") is False,
                "expected one complete development mailbox page")
        chosen = []
        for row in messages:
            require(isinstance(row, dict), "invalid mailbox result row")
            if row.get("sender") not in senders:
                continue
            original = decode(row["body"])["message"]
            require(isinstance(original, str), "mailbox envelope has no original message")
            payload = decode(original)
            if not isinstance(payload, dict) or payload.get("kind") != kind or payload.get("room_code") != code:
                continue
            require(encode(payload).decode() == original, "noncanonical lobby message")
            identifier = hash_text(row["messageId"])
            require(identifier == message_id(row["sender"], self.identity, original), "lobby message ID differs from original")
            chosen.append((row["sender"], identifier, payload))
        return chosen

    def ack(self, *identifiers):
        require(len(set(identifiers)) == len(identifiers), "duplicate mailbox message identifier")
        self.request("ack", message_ids=list(identifiers))


def invitation(terms, roster):
    return {"kind": "invite", "room_code": terms["room_code"], "terms": terms, "players": roster}


def owner_record(args, message):
    return args.state / "poker-lobby" / f"{message['room_code']}.json"


def invite(args, mailbox):
    terms = plan(read_room(args.room))
    roster = players(args.players)
    message = invitation(terms, roster)
    record = owner_record(args, message)
    record.parent.mkdir(mode=0o700, exist_ok=True)
    # Reserve the room code before sending, and mark it complete after both receipts.
    with record.open("xb") as file:
        for recipient in roster:
            mailbox.send(recipient, message)
        file.write(encode({"organizer": mailbox.identity, "invitation": message}) + b"\n")
    return {"status": "invitations_sent", "room_code": terms["room_code"]}


def one(messages, label):
    require(len(messages) == 1, f"expected exactly one {label}")
    return messages[0]


def join(args, mailbox):
    organizer = pubkey(args.organizer)
    code = checked(args.room_code, r"[0-9a-f]{32}", "room code")
    manifest = hash_text(args.manifest_sha256)
    reference = hash_text(args.peer_reference)
    _, identifier, message = one(mailbox.select("invite", code, {organizer}), "matching organizer invitation")
    exact(message, "kind room_code terms players", "invitation")
    terms = plan(message["terms"])
    roster = players(message["players"])
    require(terms["room_code"] == code and terms["poker_contract"]["manifest_sha256"] == manifest,
            "invitation names a different room or contract")
    require(roster[args.seat] == mailbox.identity, "invitation does not assign this mailbox to the selected seat")
    prepared = {"organizer": organizer, "terms": terms, "players": roster,
                "seat": args.seat, "peer_reference": reference}
    save_new(args.output, prepared)
    mailbox.send(organizer, {"kind": "registration", "room_code": code, "terms_sha256": digest(terms),
                             "seat": args.seat, "peer_reference": reference})
    mailbox.ack(identifier)
    return {"status": "seat_prepared", "room_code": code, "seat": args.seat}


def publish_roster(args, mailbox):
    terms = plan(read_room(args.room))
    roster = players(args.players)
    offer = invitation(terms, roster)
    record = owner_record(args, offer)
    require(record.is_file() and record.stat().st_size > 0, "no completed local invitation for this room")
    require(decode(record.read_bytes()) == {"organizer": mailbox.identity, "invitation": offer},
            "publication differs from this organizer's completed invitation")
    code, commitment = terms["room_code"], digest(terms)
    messages = mailbox.select("registration", code, set(roster))
    require(len(messages) == 2, "expected one authenticated registration per seat")
    peers = {}
    for sender, _, message in messages:
        exact(message, "kind room_code terms_sha256 seat peer_reference", "registration")
        seat = seat_number(message["seat"])
        reference = hash_text(message["peer_reference"])
        require(message["terms_sha256"] == commitment and roster[seat] == sender and seat not in peers,
                "registration differs from the selected room or mailbox seat")
        peers[seat] = {"seat": seat, "mailbox": sender, "peer_reference": reference}
    ordered = [peers[0], peers[1]]
    require(ordered[0]["peer_reference"] != ordered[1]["peer_reference"], "duplicate public peer reference")
    message = {"kind": "roster", "room_code": code, "terms_sha256": commitment, "roster": ordered}
    for recipient in roster:
        mailbox.send(recipient, message)
    mailbox.ack(*(identifier for _, identifier, _ in messages))
    return {"status": "roster_published", "room_code": code}


def review(args, mailbox):
    organizer = pubkey(args.organizer)
    prepared = exact(decode(args.prepared.read_bytes()), "organizer terms players seat peer_reference", "prepared seat")
    terms = plan(prepared["terms"])
    roster = players(prepared["players"])
    seat = seat_number(prepared["seat"])
    reference = hash_text(prepared["peer_reference"])
    require(prepared["organizer"] == organizer and roster[seat] == mailbox.identity,
            "prepared seat belongs to a different organizer or mailbox")
    code = terms["room_code"]
    _, identifier, message = one(mailbox.select("roster", code, {organizer}), "matching prospective roster")
    exact(message, "kind room_code terms_sha256 roster", "roster proposal")
    require(message["terms_sha256"] == digest(terms), "roster proposal changes the room terms")
    entries = message["roster"]
    require(isinstance(entries, list) and len(entries) == 2, "expected two prospective seats")
    for index, entry in enumerate(entries):
        exact(entry, "seat mailbox peer_reference", "prospective seat")
        require(seat_number(entry["seat"]) == index and entry["mailbox"] == roster[index],
                "roster proposal changes the ordered mailbox seats")
        hash_text(entry["peer_reference"])
    require(entries[seat]["peer_reference"] == reference and
            entries[0]["peer_reference"] != entries[1]["peer_reference"],
            "roster proposal changes this seat or repeats a peer reference")
    reviewed = digest({"organizer": organizer, "offer": message})
    result = {"status": "match_confirmed" if args.command == "confirm" else "roster_reviewed",
              "room_code": code, "roster_sha256": reviewed, "roster": entries}
    if args.command == "confirm":
        require(hash_text(args.digest) == reviewed, "prospective roster differs from the independently reviewed digest")
        save_new(args.prepared.with_suffix(".match.json"), result)
        mailbox.ack(identifier)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mailbox-helper", type=Path, required=True)
    parser.add_argument("--signer", type=Path, required=True)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--service-key", required=True)
    parser.add_argument("--state", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    for command, run in (("invite", invite), ("publish-roster", publish_roster)):
        entry = commands.add_parser(command)
        entry.add_argument("--room", type=Path, required=True)
        entry.add_argument("--players", nargs=2, required=True)
        entry.set_defaults(run=run)
    entry = commands.add_parser("join")
    entry.add_argument("--organizer", required=True)
    entry.add_argument("--room-code", required=True)
    entry.add_argument("--manifest-sha256", required=True)
    entry.add_argument("--seat", type=int, choices=(0, 1), required=True)
    entry.add_argument("--peer-reference", required=True)
    entry.add_argument("--output", type=Path, required=True)
    entry.set_defaults(run=join)
    for command in ("review", "confirm"):
        entry = commands.add_parser(command)
        entry.add_argument("--organizer", required=True)
        entry.add_argument("--prepared", type=Path, required=True)
        if command == "confirm":
            entry.add_argument("--digest", required=True)
        entry.set_defaults(run=review)
    args = parser.parse_args()
    try:
        result = args.run(args, Mailbox(args))
    except (ValueError, TypeError, KeyError, OSError) as error:
        parser.exit(1, f"lobby: {error}\n")
    print(encode(result).decode())


if __name__ == "__main__":
    main()
