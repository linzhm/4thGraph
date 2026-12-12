"""Poker's ordered exchanges over the player's already authenticated peer links."""

from abc import ABC, abstractmethod


SEATS = 6


class PeerExchange(ABC):
    """Keep the expected seats fixed for the lifetime of this table."""

    def __init__(self, seat, seat_count):
        if not 2 <= seat_count <= SEATS or not 0 <= seat < seat_count:
            raise ValueError("invalid table seat count or local seat")
        self.seat = seat
        self.seat_order = tuple(range(seat_count))
        self._required_peers = tuple(peer for peer in self.seat_order if peer != seat)

    @abstractmethod
    def connected_seats(self):
        """Return the seats with ready, authenticated links in the adapter."""

    @abstractmethod
    def send(self, peer, kind, value):
        """Send the existing Poker message to one bound seat."""

    @abstractmethod
    def receive(self, peer, kind):
        """Read the expected Poker message from that bound seat."""

    def ready_peers(self):
        if set(self.connected_seats()) != set(self._required_peers):
            raise ValueError("room requires every invited peer connection")
        return self._required_peers

    def exchange(self, kind, value_for):
        messages = {}
        for peer in self.ready_peers():
            if self.seat < peer:
                self.send(peer, kind, value_for(peer))
                messages[peer] = self.receive(peer, kind)
            else:
                messages[peer] = self.receive(peer, kind)
                self.send(peer, kind, value_for(peer))
        return messages

    def broadcast(self, kind, sender, value=None):
        peers = self.ready_peers()
        if sender != self.seat:
            return self.receive(sender, kind)
        for peer in peers:
            self.send(peer, kind, value)
        return value

    def agree(self, kind, value):
        if any(item != value for item in self.exchange(kind, lambda _: value).values()):
            raise ValueError(f"peers disagree on {kind}")
