"""Verify the disclosed source and owner transitions of a direct fixed-gate Lease.

The host approves the Path root, policy and node-valid selected view. This
checks allocation, BEEF membership, auction delivery and the actual Lease spends.
Script execution, currentness and parent delegation are separate checks.
"""

from dataclasses import dataclass
from importlib import import_module

import yns_namespace
from yns_beef import _feed_operation
from yns_bsv_coverage import MAX_VOUT
from yns_fourthgraph import _integer
from yns_lease_lineage import _candidate, _confirmed_transactions, _display, _outpoint, _parent, _receipt
from yns_path_source import PathPolicy, _path_request, _verified_free


# The verifier revision can advance independently of the compiled contract rules.
DIRECT_FIXED_RULES_REVISION = "168ca763860e62f7d92283eca24db0d24aa9c594"
DIRECT_FIXED_REVISION = "a1328f502338e59a147c5b9f03173941559b54c3"


def _require_revision():
    if yns_namespace.FOURTHGRAPH_REVISION != DIRECT_FIXED_REVISION:
        raise ValueError("the direct profile requires its separately approved 4thGraph revision")


@dataclass(frozen=True)
class DirectFixedProfile:
    """Locally compiled direct auction and its matching Path policy."""

    path: PathPolicy
    _auction: object
    _checkout: object


@_feed_operation
def compile_direct_fixed_profile(feed, *, chain_id, prefix_payees, price_floor, path_amount=3000):
    """Compile from host-approved inputs under the isolated direct-profile pin."""
    _require_revision()
    source = import_module("namespace_project.direct_fixed_source")
    delivery = import_module("namespace_project.direct_fixed_delivery")
    character = import_module("namespace_project.path")
    auction = source.compile_source(chain_id, prefix_payees, price_floor=price_floor)
    path = character.compile_path(delivery.free_output(auction), path_amount=path_amount)
    return DirectFixedProfile(PathPolicy(path.code, path.path_amount, path.free_output),
                              auction, feed._checkout)


@dataclass(frozen=True)
class _LeaseHead:
    event: object
    owner: bytes
    zone: bytes
    expiry_height: int


@dataclass(frozen=True)
class VerifiedDirectLease:
    """Local result for the selected generation and its authenticated source."""

    _checkout: object
    _heads: tuple
    _round_id: bytes
    opening_position: tuple
    receipts: tuple

    def lease_events(self):
        """Return the exact authenticated bodies that coverage may reference."""
        return [{"block_hash": head.event.block, "position": head.event.position[1],
                 "transaction_hex": head.event.tx.serialize().hex()} for head in self._heads]

    def spend_edges(self, confirmations):
        """Find selected confirmed Lease transitions in this authenticated round."""
        edges = []
        for head in self._heads[1:]:
            event = head.event
            txid = event.tx.txid()
            if (txid, event.block) in confirmations:
                previous = event.tx.inputs[0]
                edges.append({"txid": txid, "block_hash": event.block, "position": event.position[1],
                              "spent_outpoint": _display(previous.txid, previous.vout)})
        return edges

    def zone_before(self, position):
        """Return the active lineage's Zone immediately before a confirmed position."""
        for head in reversed(self._heads):
            if head.event.position < position:
                if position[0] >= head.expiry_height:
                    raise ValueError("parent Lease was expired at child OPEN")
                return head.zone.hex()
        raise ValueError("parent Lease had not been delivered before child OPEN")

    @_feed_operation
    def lease_candidate(self, feed, *, target):
        """Return the exact Lease output for the existing block coverage verifier."""
        _require_revision()
        head = self._heads[-1]
        event = head.event
        if (feed._checkout != self._checkout or feed.target_height(target) < event.height
                or feed.block_at_height(target, event.height) != event.block):
            raise ValueError("verified Lease head is outside the selected branch")
        fields = {
            "lease_outpoint": _display(event.tx.txid_wire(), 0),
            "round_id": self._round_id.hex(),
            "owner_hash": head.owner.hex(),
            "zone_root": head.zone.hex(),
            "expiry_height": head.expiry_height,
        }
        return fields, event.tx.outputs[0], event.position


def _control_parent(indexed, event, role):
    if not event.tx.inputs or event.tx.inputs[0].vout != 0:
        raise ValueError(f"{role} must use its predecessor's output zero")
    return _parent(indexed, event.tx.inputs[0], event, role)


def _auction_chain(indexed, settlement):
    """Follow the auction pair backwards to OPEN and the Free it consumed."""
    step = settlement
    reverse = []
    while len(step.tx.inputs) == 3:
        reverse.append(step)
        step = _control_parent(indexed, step, "direct auction predecessor")
    if not reverse or len(step.tx.inputs) != 2:
        raise ValueError("the sourced Free must pass through OPEN before SETTLE")
    free = _control_parent(indexed, step, "direct OPEN Free")
    return free, (step, *reversed(reverse))


def _funding(indexed, event, expected_inputs):
    if len(event.tx.inputs) != expected_inputs:
        raise ValueError("wrong input count on direct auction transition")
    selected = event.tx.inputs[-1]
    return _parent(indexed, selected, event, "direct funding").tx.serialize(), selected.vout


def _lease_chain(indexed, terminal):
    """Find the SETTLE by following actual input zero from the requested Lease."""
    reverse = []
    while len(terminal.tx.inputs) == 2:
        reverse.append(terminal)
        terminal = _control_parent(indexed, terminal, "direct Lease predecessor")
    return terminal, tuple(reversed(reverse))


def _lease_transition(policy, indexed, previous_txid, previous_output, current):
    lease = import_module("namespace_project.direct_fixed_lease")
    old = lease.lease_state(policy, previous_output)
    if not current.tx.outputs:
        raise ValueError("direct Lease transition has no successor")
    new = lease.lease_state(policy, current.tx.outputs[0])
    if new.owner != old.owner:
        action = "transfer"
    elif new.zone != old.zone:
        action = "update"
    else:
        action = "renew"
    funding, funding_vout = _funding(indexed, current, 2)
    candidate = lease.lease_candidate_from_prevout(
        policy, previous_txid, 0, previous_output, funding, funding_vout,
        action=action, owner=new.owner, zone=new.zone, credits=new.credits,
    )
    return action, candidate, new


@_feed_operation
def verify_direct_fixed_source(payload, feed, *, target, root_outpoint, label,
                               path_txids, lease_outpoint, profile):
    """Rebuild a fixed-gate auction and owner transitions from the actual allocation.

    The request names only the approved Path root, label, Path steps and end
    outpoint. The OPEN and BID transactions are derived from actual input
    edges on the selected view. The initial participant table is recomputed
    from OPEN and every BID recomputes its successor table and payments.
    """
    return _verify_confirmed_direct_fixed_source(
        _confirmed_transactions(payload, feed, target), feed, root_outpoint=root_outpoint,
        label=label, path_txids=path_txids, lease_outpoint=lease_outpoint, profile=profile,
    )


def _verify_confirmed_direct_fixed_source(indexed, feed, *, root_outpoint, label,
                                          path_txids, lease_outpoint, profile):
    """Rebuild from BEEF already authenticated for the caller's selected branch."""
    _require_revision()
    if type(profile) is not DirectFixedProfile or profile._checkout != feed._checkout:
        raise ValueError("expected a locally compiled direct profile")
    path = _path_request(root_outpoint, label, path_txids, profile.path)
    final_txid, final_vout = _outpoint("requested direct Lease", lease_outpoint)
    if final_vout != 0:
        raise ValueError("the direct policy delivers the Lease at output zero")

    path_free, _ = _verified_free(path, profile.path, indexed, feed.tx)
    terminal = indexed.get(final_txid)
    if terminal is None:
        raise ValueError("BEEF must prove the exact requested Lease transaction")

    # Derive every generation from actual outpoints. All backwards edges
    # have strictly decreasing confirmed positions in the selected view.
    rounds = []
    while True:
        settlement, successors = _lease_chain(indexed, terminal)
        free, auction_chain = _auction_chain(indexed, settlement)
        if free.tx.outputs[0] != profile.path.free_output:
            raise ValueError("OPEN must spend the canonical Free output")
        rounds.append((free, auction_chain, successors))
        if free.tx.txid_wire() == path_free:
            break
        terminal = _control_parent(indexed, free, "direct RELEASE predecessor")

    spent, receipts = set(), []
    heads = ()
    for free, auction_chain, successors in reversed(rounds):
        if heads:
            release = _release_candidate(indexed, free, heads[-1].event, profile, feed.tx)
            _candidate("RELEASE", free.tx, release, spent)
            receipts.append(_receipt("release", free))
        heads, round_id = _verify_round(indexed, feed, profile._auction, free, auction_chain,
                                        successors, spent, receipts)
    return VerifiedDirectLease(feed._checkout, tuple(heads), round_id, auction_chain[0].position, tuple(receipts))


def _release_candidate(indexed, release, previous, profile, tx):
    # The approved node validates the owner witness. Independently rebuild
    # the no-change transaction returning the Lease reserve as its only Free.
    from namespace_project.direct_fixed_delivery import _fee, _funding_output

    funding, vout = _funding(indexed, release, 2)
    sponsor = tx.Transaction.parse(funding)
    output = _funding_output(sponsor, vout)
    _fee(output.value, 1, tx.MAX_MONEY)
    return tx.Transaction((tx.Input(previous.tx.txid_wire(), 0), tx.Input(sponsor.txid_wire(), vout)),
                          (profile.path.free_output,))


def _verify_quotes(indexed, feed, policy, free, quotes, spent, receipts):
    delivery = import_module("namespace_project.direct_fixed_delivery")
    auction = import_module("namespace_project.direct_fixed_bid")
    fees = {"min_fee_sats": 1, "max_fee_sats": feed.tx.MAX_MONEY}
    opening, *bids = quotes

    # Pair fields select the proposed values only. The builders below
    # reconstruct the actual inputs, full locking outputs and time fields.
    state, _, gate = auction._pair_state(opening.tx, policy)
    sponsor, sponsor_vout = _funding(indexed, opening, 2)
    prepared = delivery.prepare_open(
        policy, free.tx.serialize(), 0, sponsor, sponsor_vout,
        bidder=state[33:53], zone=state[53:85], gate_height=gate, **fees,
    )
    _candidate("OPEN", opening.tx, prepared.transaction, spent)
    receipts.append(_receipt("open", opening))
    table, previous = prepared.opening_table, opening

    for current in bids:
        state, quote, _ = auction._pair_state(current.tx, policy)
        sponsor, sponsor_vout = _funding(indexed, current, 3)
        prepared = auction.prepare_bid(
            policy, previous.tx.serialize(), sponsor, sponsor_vout, table,
            bidder=state[33:53], zone=state[53:85], quote=quote,
            prefix_payees=policy.prefix_payees, **fees,
        )
        _candidate("BID", current.tx, prepared.transaction, spent)
        receipts.append(_receipt("bid", current))
        table, previous = prepared.successor_table, current

    return previous, gate


@_feed_operation
def verify_direct_quotes(payload, feed, *, target, root_outpoint, label, path_txids, quote_txids, profile):
    """Authenticate one initial Path round through OPEN or BID. No unspent claim."""
    _require_revision()
    if type(profile) is not DirectFixedProfile or profile._checkout != feed._checkout:
        raise ValueError("expected a locally compiled direct profile")
    indexed = _confirmed_transactions(payload, feed, target)
    path = _path_request(root_outpoint, label, path_txids, profile.path)
    free_id, _ = _verified_free(path, profile.path, indexed, feed.tx)
    free = indexed[free_id]
    if not quote_txids or free.tx.outputs[0] != profile.path.free_output:
        raise ValueError("expected an initial direct auction from the Path Free")
    quotes = [indexed[_outpoint("quote", {"txid": txid, "vout": 0})[0]] for txid in quote_txids]
    for parent, child in zip([free, *quotes[:-1]], quotes):
        if _control_parent(indexed, child, "quote") is not parent:
            raise ValueError("disconnected auction quote")
    receipts = []
    _verify_quotes(indexed, feed, profile._auction, free, quotes, set(), receipts)
    return tuple(receipts)


def _verify_round(indexed, feed, policy, free, auction_chain, successors, spent, receipts):
    source = import_module("namespace_project.direct_fixed_source")
    delivery = import_module("namespace_project.direct_fixed_delivery")
    auction = import_module("namespace_project.direct_fixed_bid")
    fees = {"min_fee_sats": 1, "max_fee_sats": feed.tx.MAX_MONEY}
    *quotes, closing = auction_chain
    previous, gate = _verify_quotes(indexed, feed, policy, free, quotes, spent, receipts)
    sponsor, sponsor_vout = _funding(indexed, closing, 3)
    prepared = delivery.prepare_settle(policy, previous.tx.serialize(), sponsor, sponsor_vout, **fees)
    _candidate("SETTLE", closing.tx, prepared.transaction, spent)
    if closing.height < gate:
        raise ValueError("SETTLE is outside the approved absolute height gate")
    receipts.append(_receipt("settle", closing))
    expiry = _integer("direct Lease expiry", closing.height + source.TERM_FIXTURE, MAX_VOUT)
    state, _, _ = auction._pair_state(previous.tx, policy)
    heads = [_LeaseHead(closing, state[33:53], state[53:85], expiry)]
    for current in successors:
        previous = heads[-1].event.tx
        action, candidate, new = _lease_transition(policy, indexed, previous.txid_wire(), previous.outputs[0], current)
        _candidate(action.upper(), current.tx, candidate, spent)
        expiry = _integer("direct Lease expiry", closing.height + new.credits, MAX_VOUT)
        heads.append(_LeaseHead(current, new.owner, new.zone, expiry))
        receipts.append(_receipt(action, current))
    return heads, state[1:33]
