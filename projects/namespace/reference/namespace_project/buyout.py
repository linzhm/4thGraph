"""Unsigned v5 spend constructors. No chain view, keys or signing."""
from dataclasses import dataclass
from struct import pack

from .direct_fixed_bid import payments, script, tx
from .direct_fixed_delivery import _funding_output
from .direct_fixed_lease import lease_state, MAX_CREDITS
from .direct_fixed_source import MAX_QUOTE


@dataclass(frozen=True)
class Terms:
    price: int
    shares: tuple
    net: int
    credits: int

    def intent(self):
        return b"\x05" + pack("<Q", self.price) + bytes(48)


def terms(policy, old, price):
    if type(price) is not int or not 5 < price <= MAX_QUOTE - 7000:
        raise ValueError("expected a funded price leaving a positive seller output")
    credits = old.credits if policy.inherit_buyout else old.credits + policy.renewal_credits
    if credits > MAX_CREDITS:
        raise ValueError("renewal exceeds credit limit")
    shares = tuple(price // 64 + int(price % 64 > i) for i in range(5))
    return Terms(price, shares, price - sum(shares), credits)


def lock(policy, original, data):
    return tx.Output(original.value, script.push(data) + b"\xab" + policy.lease_code)


def payment(value, address):
    return tx.Output(value, payments.p2pkh_lock(address))


def spend(parent, funding, index, outputs, fee):
    sponsor = _funding_output(funding, index)
    inputs = tx.Input(parent.txid_wire(), 0), tx.Input(funding.txid_wire(), index)
    if inputs[0].outpoint() == inputs[1].outpoint():
        raise ValueError("repeated input")
    if fee <= 0 or parent.outputs[0].value + sponsor.value != sum(o.value for o in outputs) + fee:
        raise ValueError("unbalanced sale")
    return tx.Transaction(inputs, tuple(outputs))


def listed_output(policy, original, sale):
    state = original.script[2:131]
    return lock(policy, original, b"\x05" + state[1:89] + pack("<Q", sale.price) + state[97:])


def prepare_listing(policy, lease, price, funding, index, fee):
    original = lease.outputs[0]
    sale = terms(policy, lease_state(policy, original), price)
    return spend(lease, funding, index, [listed_output(policy, original, sale)], fee), sale


def read_listing(policy, lease, listing):
    original = lease.outputs[0]
    old = lease_state(policy, original)
    if (len(listing.inputs) != 2 or len(listing.outputs) != 1
            or listing.inputs[0].outpoint() != tx.Input(lease.txid_wire(), 0).outpoint()):
        raise ValueError("listing does not spend the supplied Lease")
    sale = terms(policy, old, int.from_bytes(listing.outputs[0].script[91:99], "little"))
    if listing.outputs[0] != listed_output(policy, original, sale):
        raise ValueError("listing successor mismatch")
    return old, sale


def prepare_purchase(policy, lease, listing, buyer, funding, index, fee):
    old, sale = read_listing(policy, lease, listing)
    if len(buyer) != 20 or buyer == old.owner:
        raise ValueError("expected a new buyer")
    if tx.Input(funding.txid_wire(), index).outpoint() in (i.outpoint() for i in listing.inputs):
        raise ValueError("listing already consumed the funding input")
    original = lease.outputs[0]
    state = original.script[2:131]
    new_state = state[:33] + buyer + old.zone + pack("<I", sale.credits) + state[89:]
    payees = policy.prefix_payees[:5]
    outputs = [lock(policy, original, new_state)]
    outputs.extend(payment(value, key) for key, value in zip(payees, sale.shares, strict=True) if value)
    outputs.append(payment(sale.net, old.owner))
    if not policy.inherit_buyout:
        outputs.extend(payment(400, key) for key in payees)
    return spend(listing, funding, index, outputs, fee)


CANCEL_INTENT = b"\x08" + bytes(56)


def prepare_cancel(policy, lease, listing, funding, index, fee):
    """Role 05 only. The caller must select the v7 lock and authorize as owner."""
    read_listing(policy, lease, listing)
    if tx.Input(funding.txid_wire(), index).outpoint() in (i.outpoint() for i in listing.inputs):
        raise ValueError("listing already consumed the funding input")
    return spend(listing, funding, index, [lease.outputs[0]], fee)


def raise_outputs(policy, original, high, bidder, paid, target):
    """Same role 07, replacing only the leader and the paid quote."""
    seller = lease_state(policy, original).owner
    successor = high[:33] + bidder + high[53:129] + pack("<Q", target.price) + high[137:]
    outputs = [lock(policy, original, successor), payment(paid.price, high[33:53])]
    for key, before, after in zip(policy.prefix_payees[:5], paid.shares, target.shares, strict=True):
        if after > before:
            outputs.append(payment(after-before, key))
    if target.net > paid.net:
        outputs.append(payment(target.net-paid.net, seller))
    return outputs


def prepare_raise(policy, lease, current, bidder, quote, funding, index, fee):
    """Unsigned v9 candidate. Caller checks origin and unspentness independently."""
    original = lease.outputs[0]
    old = lease_state(policy, original)
    high = current.outputs[0].script[2:163]
    if (len(high) != 161 or high[:33] != b"\x07" + old.round_id or high[141:] != old.owner
            or high[53:85] != old.zone or high[97:129] != original.script[99:131]
            or current.outputs[0] != lock(policy, original, high)):
        raise ValueError("expected the current matching mixed high state")
    paid = terms(policy, old, int.from_bytes(high[129:137], "little"))
    target = terms(policy, old, quote)
    if (len(bidder) != 20 or bidder == high[33:53] or int.from_bytes(high[85:89], "little") != paid.credits
            or quote < paid.price + (paid.price+15)//16 or quote >= int.from_bytes(high[89:97], "little")):
        raise ValueError("invalid secondary raise")
    outputs = raise_outputs(policy, original, high, bidder, paid, target)
    return spend(current, funding, index, outputs, fee), b"\x01" + pack("<Q", quote)
