"""Verify the complete disclosed source of a fixed pay/g1 Lease.

The caller supplies the authentic Root outpoint, approved compiled policies,
requested Lease outpoint and a selected native-valid BSV view. This verifier
checks BEEF inclusion and YNS transitions along the actual input lineage.
It neither executes Bitcoin Script nor claims the requested output is current.
"""

from copy import copy
from dataclasses import dataclass, replace

from yns_beef import _feed_operation, verify_beef_v1
from yns_bsv_coverage import MAX_VOUT, _hash_bytes
from yns_fourthgraph import _fields, _integer
from yns_namespace import approved_session


@dataclass(frozen=True)
class _Confirmed:
    tx: object
    block: str
    position: tuple

    @property
    def height(self):
        return self.position[0]


@dataclass(frozen=True)
class _Head:
    confirmed: _Confirmed
    phase: str
    vout: int
    auction: object = None


def _outpoint(name, row):
    _fields(name, row, ("txid", "vout"))
    return _hash_bytes(name, row["txid"]), _integer(f"{name} output index", row["vout"], MAX_VOUT)


def _display(txid, vout):
    return {"txid": txid[::-1].hex(), "vout": vout}


def _candidate(name, actual, expected, spent):
    unsigned = replace(actual, inputs=tuple(replace(item, script=b"") for item in actual.inputs))
    if unsigned != expected:
        raise ValueError(f"{name} does not match the approved ordered inputs and outputs")
    outpoints = {item.outpoint() for item in actual.inputs}
    if len(outpoints) != len(actual.inputs) or spent.intersection(outpoints):
        raise ValueError(f"{name} repeats an already consumed source outpoint")
    spent.update(outpoints)


def _parent(indexed, item, child, role):
    parent = indexed.get(item.txid)
    if parent is None:
        raise ValueError(f"missing confirmed {role} transaction {item.txid[::-1].hex()}")
    if item.vout >= len(parent.tx.outputs) or parent.position >= child.position:
        raise ValueError(f"{role} does not name an earlier confirmed output")
    return parent


def _pair_fields(output, pair):
    # PairTemplate role 0 begins with the canonical 93-byte state push.
    # Its counterpart, amount, exact round and full code are checked by
    # reconstruction of the complete OPEN/BID output vectors.
    script = output.script
    if script[:3] != b"\x4c\x5d\x00" or script[95:] != b"\xab" + pair.code:
        raise ValueError("expected the approved role-zero auction output")
    return script[35:55], script[55:87], int.from_bytes(script[87:95], "little")


def _change(transition, first):
    extras = transition.outputs[first:]
    if not extras:
        return None
    if len(extras) != 1:
        raise ValueError("Lease transition has unexpected extra outputs")
    value, script = extras[0].value, extras[0].script
    if len(script) != 25 or script[:3] != b"\x76\xa9\x14" or script[-2:] != b"\x88\xac":
        raise ValueError("Lease change must use the approved P2PKH output format")
    return value, script[3:23]


def _lease_transition(lease, current, previous, funding, funding_vout):
    old, new = lease.state(previous.tx.outputs[0]), lease.state(current.tx.outputs[0])
    if new.owner != old.owner:
        action = "transfer"
    elif new.zone != old.zone:
        action = "update"
    else:
        action = "renew"
    lease.check_transition(action, old, new, height=current.height)
    change = _change(current.tx, 2 if action == "renew" else 1)
    return action, lease.candidate(action, previous.tx, funding.tx, funding_vout, new, change=change)


def _confirmed_transactions(payload, feed, target):
    indexed = {}
    for event in verify_beef_v1(payload, feed, target=target):
        transaction = feed.tx.Transaction.parse(bytes.fromhex(event["transaction_hex"]))
        block = event["block_hash"]
        indexed[transaction.txid_wire()] = _Confirmed(
            transaction, block, (feed.target_height(block), event["position"]),
        )
    return indexed


def _receipt(action, event):
    return {"operation": action, "txid": event.tx.txid(), "block_hash": event.block, "height": event.height}


def _segment(terminal, head, indexed):
    # Follow actual input zero backwards from the requested endpoint. Known
    # positions strictly decrease, and the retained checkpoint is the only cut.
    base = head.confirmed
    base_txid = base.tx.txid_wire()
    steps = []
    cursor = terminal
    while cursor is not base:
        steps.append(cursor)
        prevout = cursor.tx.inputs[0]
        if prevout.txid == base_txid:
            if prevout.vout != head.vout or base.position >= cursor.position:
                raise ValueError("invalid edge to the verified source checkpoint")
            cursor = base
        else:
            cursor = _parent(indexed, prevout, cursor, "YNS predecessor")
            if prevout.vout != 0:
                raise ValueError("wrong predecessor output role on the Root-to-Lease path")
    return reversed(steps)


class LeaseSourceVerifier:
    """Incremental source verifier for one locally pinned fixed-slot policy.

    Only this instance can create the retained checkpoint through verification.
    The service sends BEEF for the next segment, never a serialized checkpoint.
    Each advance requires an independently selected native-valid BSV branch;
    its consensus validation supplies exclusion of cross-segment double spends.
    """

    def __init__(self, *, root_outpoint, program, lease):
        self._program = program
        self._lease = lease
        self._root = _outpoint("authentic Root outpoint", root_outpoint)
        self._head = None
        self._root_confirmed = None
        self._check_policy()

    def _check_policy(self):
        pair = self._program.pair
        if pair.lease_code != self._lease.code or pair.lease_amount != self._lease.amount:
            raise ValueError("approved auction policy does not deliver the approved Lease")

    def fork(self):
        """Copy the checkpoint for a batch; publish it after its source session succeeds.

        Source sessions check code and do not imply a transaction across operations.
        """
        return copy(self)

    def _require_on_branch(self, confirmed, feed, target):
        if (feed.target_height(target) < confirmed.height
                or feed.block_at_height(target, confirmed.height) != confirmed.block):
            raise ValueError("verified source checkpoint is outside the selected branch")

    def _lease_fields(self, head):
        state = self._lease.state(head.confirmed.tx.outputs[head.vout])
        return {
            "lease_outpoint": _display(head.confirmed.tx.txid_wire(), head.vout),
            "round_id": state.round_id.hex(), "owner_hash": state.owner.hex(),
            "zone_root": state.zone.hex(), "expiry_height": state.expiry,
        }

    @_feed_operation
    def lease_candidate(self, feed, *, target):
        """Return the retained Lease and its output for an independent status check."""
        head = self._head
        if head is None or head.phase != "lease":
            raise ValueError("Lease lineage does not contain SETTLE")
        self._require_on_branch(head.confirmed, feed, target)
        return self._lease_fields(head), head.confirmed.tx.outputs[head.vout], head.confirmed.position

    def _root_head(self, indexed):
        txid, vout = self._root
        root = indexed.get(txid)
        program = self._program
        if (root is None or vout >= len(root.tx.outputs)
                or root.tx.outputs[vout] != program.pair.tx.Output(program.root_amount, program.root_lock)):
            raise ValueError("BEEF must prove the exact independently configured Root output")
        return _Head(root, "root", vout)

    def _transition(self, head, current, indexed, funding_context, used, spent):
        program = self._program
        pair = program.pair
        previous = head.confirmed.tx

        def funding(slot, input_count):
            if len(current.tx.inputs) != input_count:
                raise ValueError("unexpected number of protocol and funding inputs")
            item = current.tx.inputs[slot]
            parent = _parent(funding_context, item, current, "funding")
            if item.txid in indexed:
                used.add(item.txid)
            return parent, item.vout

        auction = None
        if head.phase == "root":
            action, phase = "allocation", "free"
            candidate = program.allocate(previous, head.vout)
        elif head.phase == "free":
            action, phase = "open", "auction"
            fund, vout = funding(1, 2)
            leader, zone, price = _pair_fields(current.tx.outputs[0], pair)
            auction = program.first_state(previous, leader, zone, price)
            if auction.price < program.minimum_price:
                raise ValueError("OPEN is below the approved opening floor")
            candidate = program.opening(previous, fund.tx, auction, funding_vout=vout)
        elif head.phase == "lease":
            phase = "lease"
            fund, vout = funding(1, 2)
            action, candidate = _lease_transition(self._lease, current, head.confirmed, fund, vout)
        elif len(current.tx.inputs) == 2:
            action, phase = "settle", "lease"
            if not pair.close_height < current.height < pair.expiry_height:
                raise ValueError("SETTLE did not confirm after locktime and before initial expiry")
            candidate = pair.settlement(previous, head.auction)
        else:
            action, phase = "bid", "auction"
            fund, vout = funding(2, 3)
            leader, zone, price = _pair_fields(current.tx.outputs[0], pair)
            auction = replace(head.auction, leader=leader, zone=zone, price=price)
            if auction.price * 10 < head.auction.price * 11:
                raise ValueError("BID is below the required ten percent increase")
            candidate = pair.bid(previous, fund.tx, head.auction, auction, funding_vout=vout)
        _candidate(action.upper(), current.tx, candidate, spent)
        used.add(current.tx.txid_wire())
        return action, _Head(current, phase, 0, auction)

    def advance(self, payload, feed, *, target, final_outpoint):
        """Check a full prefix on first use, then consume only new proof material."""
        with approved_session(feed._checkout):
            staged = copy(self)
            result = staged._advance(payload, feed, target=target, final_outpoint=final_outpoint)
        self._head = staged._head
        self._root_confirmed = staged._root_confirmed
        return result

    def _advance(self, payload, feed, *, target, final_outpoint):
        endpoint = _outpoint("requested source outpoint", final_outpoint)
        indexed = _confirmed_transactions(payload, feed, target)
        used, spent, events = set(), set(), []
        head = self._head
        root = self._root_confirmed
        if head is None:
            head = self._root_head(indexed)
            root = head.confirmed
            used.add(self._root[0])
            events.append(_receipt("root", head.confirmed))
        else:
            self._require_on_branch(head.confirmed, feed, target)
        terminal = indexed.get(endpoint[0])
        if terminal is None:
            raise ValueError("BEEF must prove the exact requested source transaction")
        if self._head is not None and terminal.tx.txid_wire() == head.confirmed.tx.txid_wire():
            raise ValueError("a source delta must advance to a new transaction")

        funding_context = {self._root[0]: root, head.confirmed.tx.txid_wire(): head.confirmed, **indexed}
        for current in _segment(terminal, head, indexed):
            action, head = self._transition(head, current, indexed, funding_context, used, spent)
            events.append(_receipt(action, current))
        if endpoint[1] != head.vout:
            raise ValueError("requested source outpoint has the wrong output index")
        if indexed.keys() != used:
            raise ValueError("BEEF contains transactions outside the derived source set")

        result = {
            "root_outpoint": _display(*self._root), "target": target.lower(), "height": feed.target_height(target),
            "phase": head.phase, "events": events, "currentness": "not_checked",
        }
        if head.phase == "lease":
            result.update(self._lease_fields(head), scope="pay/g1-confirmed-lease-source-only")
        else:
            result.update({"scope": "pay/g1-confirmed-source-only", "outpoint": _display(*endpoint)})
        self._head = head
        self._root_confirmed = root
        return result


@_feed_operation
def verify_lease_lineage(payload, feed, *, target, root_outpoint, final_outpoint, program, lease):
    """Verify from the independently configured Root through a requested Lease."""
    if _outpoint("requested Lease outpoint", final_outpoint)[1] != 0:
        raise ValueError("the requested Lease must be output zero")
    verifier = LeaseSourceVerifier(root_outpoint=root_outpoint, program=program, lease=lease)
    result = verifier.advance(payload, feed, target=target, final_outpoint=final_outpoint)
    if result.pop("phase") != "lease":
        raise ValueError("Lease lineage does not contain SETTLE")
    return result
