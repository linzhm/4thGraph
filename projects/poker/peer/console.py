"""Render one player's view on its terminal, separately from the public trace."""

import sys

from mesh import encode, require
from poker_v1 import Move


def cards(values):
    ranks, suits = "23456789TJQKA", "CDHS"
    return " ".join(ranks[card % 13] + suits[card // 13] for card in values) or "(none)"


class Console:
    def __init__(self, seat):
        self.seat = seat

    def say(self, message):
        print(message, file=sys.stderr, flush=True)

    def offer_invite(self, path, endpoint, identity, fingerprint):
        self.say(f"Public invitation for seat {self.seat} | {path}")
        self.say(f"Share separately with peers | {endpoint} {identity} {fingerprint}")

    def approve_invite(self, path, peer):
        self.say(f"Copy seat {peer}'s public invitation to {path}")
        self.say(f"Confirm seat {peer} | Enter separately verified IPv4:port, identity key and certificate SHA256")
        fields = sys.stdin.readline().lower().split()
        if len(fields) != 3:
            raise ValueError("enter three verified invitation values")
        return fields

    def confirm_room(self, setup, commitment):
        self.say("Review the public room terms, ordered seats and invitation pins")
        policy = "allowed" if setup["terms"].get("allow_viewers", False) else "closed"
        self.say(f"Read-only viewers | {policy}")
        self.say(encode(setup["terms"]).decode())
        for peer in setup["roster"]:
            self.say(f"Seat {peer['seat']} | {peer['endpoint']} {peer['identity_key']} {peer['certificate_sha256']}")
        self.say(f"Room confirmation | Type confirm {commitment}")
        require(sys.stdin.readline().split() == ["confirm", commitment], "room declined by local seat")

    def dealt(self, values):
        self.say(f"Your hole cards (seat {self.seat}) | {cards(values)}")

    def state(self, game, legal):
        state = game.state
        if legal.moves == (Move.SETTLE,):
            next_step = "showdown"
        elif legal.moves == (Move.REVEAL_BOARD,):
            next_step = f"board reveal by seat {legal.seat}"
        else:
            next_step = f"action by seat {legal.seat}"
        self.say(f"{state.street.name.title()} | Board {cards(state.board)} | Next {next_step} | To match {state.price}")

    def read_move(self, moves, bounds):
        options = [move.value for move in moves]
        if bounds is not None:
            options[options.index("raise_to")] = f"raise_to TOTAL [{bounds[0]}-{bounds[1]}]"
        self.say(f"Your action ({', '.join(options)})")
        line = sys.stdin.readline()
        if not line:
            raise EOFError("terminal closed before this hand settled")
        parts = line.split()
        if len(parts) == 2 and parts[0] == "raise_to":
            return parts[0], int(parts[1])
        if len(parts) != 1:
            raise ValueError("enter a single action or raise_to TOTAL")
        return parts[0], None

    def settlement(self, terminal, openings, table, roster):
        revealed = {opening.slot: opening.card for opening in openings}
        for seat in range(len(roster)):
            hand = [revealed[opening.slot] for opening in table.holes if opening.recipient == seat]
            self.say(f"Showdown seat {seat} | {cards(hand)}")
        payments = {payment["script"]: payment["sats"] for payment in terminal["payments"]}
        self.say(f"Settlement {terminal['settlement']} | Confirmed by all {len(roster)} seats")
        for seat, player in enumerate(roster):
            self.say(f"Paid seat {seat} | {payments[player['payout_script']]} synthetic sats")
