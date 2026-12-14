"""Fixture-only Lease entry decisions. No spend authority or public transaction API."""
from hashlib import new, sha256
import json

from namespace_project.direct_fixed_lease import lease_state
from namespace_project.direct_fixed_source import MAX_QUOTE


def phase(confirmed, inclusion, window):
    """#495 inclusion rule over hypothetical heights only."""
    if not all(type(h) is int and h >= 0 for h in (confirmed, inclusion)) or inclusion <= confirmed:
        raise ValueError("expected successive block heights")
    return "bid" if inclusion - confirmed <= window else "settle"


def entry(policy, lease, live, *, public_key=None, floor=None, epoch=None, inclusion=None):
    previous = lease_state(policy, lease.outputs[0])
    if (lease.txid_wire(), 0) not in live:
        raise ValueError("Lease already consumed")
    common = dict(name="mo.yes", lease=[lease.txid(), 0], owner=previous.owner.hex(),
                  executable=False, authorized=False)
    if public_key is None:
        if (type(epoch) is not int or epoch < 0 or type(inclusion) is not int or floor is not None
                or inclusion < epoch + previous.credits + policy.grace_blocks):
            raise ValueError("public OPEN requires end of grace")
        return dict(common, mode="public", renewal_allowed_until_open=True, assumed_open=inclusion)
    if new("ripemd160", sha256(public_key).digest()).digest() != previous.owner:
        raise ValueError("wrong listing owner")
    if type(floor) is not int or not policy.price_floor <= floor <= MAX_QUOTE:
        raise ValueError("unsupported fixture floor")
    terms = dict(common, mode="holder", floor_sats=floor, blocks_at_listing=0,
                 blocks_at_first_offer=policy.term_blocks if policy.deploy_digest else 52_500,
                 blocks_at_settle=0, blocks_at_raise=0)
    raw = json.dumps(terms, sort_keys=True, separators=(",", ":")).encode()
    return dict(terms, intent_sha256=sha256(b"offline/mo.yes/listing/v1\0" + raw).hexdigest())


def inspect_entries(policy, holder, lease, live, sponsor, public_key, floor, fees, epoch):
    first_open = epoch + lease_state(policy, lease.outputs[0]).credits + policy.grace_blocks
    public = entry(policy, lease, live, epoch=epoch, inclusion=first_open)
    voluntary = entry(policy, lease, live, public_key=public_key, floor=floor)
    for invalid in (dict(epoch=epoch, inclusion=first_open - 1), dict(public_key=b"\x03" + public_key[1:], floor=floor),
                    dict(public_key=public_key, floor=policy.price_floor - 1)):
        try:
            entry(policy, lease, live, **invalid)
        except ValueError:
            continue
        raise ValueError("invalid listing accepted")
    old = lease_state(policy, lease.outputs[0])
    # Ordinary renewal only. Its digest cannot authorize a sale or bind a reserve.
    renewed = holder.prepare_lease(policy, lease.serialize(), sponsor.serialize(), 6,
                                   action="renew", owner=old.owner, zone=old.zone,
                                   credits=old.credits + policy.renewal_credits,
                                   owner_public_key=public_key, **fees)
    successor = lease_state(policy, renewed.transaction.outputs[0])
    if (renewed.transaction.inputs[0].txid != lease.txid_wire()
            or successor.owner != old.owner or successor.zone != old.zone
            or successor.credits != old.credits + policy.renewal_credits):
        raise ValueError("renewal lost the holder, Zone or term")
    # Required product outcomes only. The existing transfer preserves credits.
    expiry = epoch + old.credits
    extended = expiry + voluntary["blocks_at_first_offer"]
    targets = dict(direct_transfer=extended, listing=expiry, first_before_expiry=extended, sold=extended,
                   no_offer=expiry, first_after_expiry=None, atomic_transfer_renewal_available=False)
    return dict(required_expiry=targets, public=public, holder=voluntary, renewal_fixture_credits=policy.renewal_credits,
                renewed_credits=successor.credits, assumed_renewed_expiry=epoch + successor.credits,
                invalid_entries_rejected=True, ordinary_renewal_zone=successor.zone.hex(),
                listing_fee_charged=False, atomic_lease_open_available=False)


def downstream_fixture(policy, auction, lease, terms, winner, zone, fees):
    """Conditional on a first funded offer. No Lease OPEN transaction or seller payouts."""
    from namespace_project.direct_fixed_bid import script, tx
    from namespace_project.direct_fixed_source import RESERVE

    price = terms.get("floor_sats", policy.price_floor)
    raised = price + (price + 15) // 16
    if raised + 5000 > MAX_QUOTE:
        raise ValueError("fixture needs room for a funded raise")
    # A disconnected fixture source intentionally cannot spend the actual Lease.
    seed = sha256(json.dumps(terms, sort_keys=True).encode()).digest()
    first_buyer = b"\x33" * 20
    encoded = price.to_bytes(8, "little")
    table = first_buyer + encoded
    h = 200 + policy.bid_blocks
    delivery_height = h + policy.bid_blocks + 1
    state = (seed + first_buyer + lease_state(policy, lease.outputs[0]).zone + encoded
             + delivery_height.to_bytes(4, "little") + sha256(table).digest() + encoded)
    pair = tx.Transaction((tx.Input(seed, 0),), tuple(
        tx.Output(value, script.push(bytes([role]) + state) + b"\xab" + policy.auction_code)
        for role, value in enumerate((RESERVE - 1, 1))))
    sponsor = tx.Transaction((tx.Input(seed, 1),), (tx.Output(raised + 5000, b"\x51"),
                                                   tx.Output(5000, b"\x51")))
    if phase(200, h, policy.bid_blocks) != "bid" or phase(h, delivery_height, policy.bid_blocks) != "settle":
        raise ValueError("unexpected fixture schedule")
    bid = auction.construct_bid(policy, pair.serialize(), sponsor.serialize(), 0, table,
                                bidder=winner, zone=zone, quote=raised,
                                prefix_payees=policy.prefix_payees, **fees).transaction
    delivered = auction.construct_settle(policy, bid.serialize(), sponsor.serialize(), 1, **fees).transaction
    if bid.outputs[2].value != price or lease_state(policy, delivered.outputs[0]).owner != winner:
        raise ValueError("unexpected compensation or winner")
    return delivered, dict(scope="disconnected_post_open_fixture", first_offer=price,
                           raise_to=raised, previous_buyer_compensation=bid.outputs[2].value,
                           seller_payment_modeled=False, renewed_term_carried=False)


def bid_series(policy, auction, opening, opener, fees, fresh, rounds):
    """Independent unsigned branch from the same OPEN, with synthetic heights."""
    from time import perf_counter
    import sys
    from namespace_project.direct_fixed_bid import tx, _read_pair

    parent, table = opening.transaction, opening.opening_table
    old, height = policy.price_floor, 107
    rows = []
    started = perf_counter()
    for i in range(1, rounds + 1):
        quote = old + (old + 15) // 16
        bidder = sha256((i if fresh else 1).to_bytes(2, "little")).digest()[:20] if fresh or i % 2 else opener
        funding = tx.Transaction((tx.Input(sha256(bytes([fresh]) + i.to_bytes(2, "little")).digest(), 0),),
                                 (tx.Output(quote + 5000, b"\x51"),))
        try:
            bid = auction.construct_bid(policy, parent.serialize(), funding.serialize(), 0, table,
                                        bidder=bidder, zone=bytes(32), quote=quote,
                                        prefix_payees=policy.prefix_payees, **fees)
        except Exception as exc:
            exc.add_note(f"BID {i}, fresh={fresh}, quote={quote}, elapsed={perf_counter()-started:.2f}s")
            raise
        child, table = bid.transaction, bid.successor_table
        _, actual, people, _ = _read_pair(child, policy, table)
        paid = sum(o.value for o in child.outputs)
        supplied = sum(o.value for o in parent.outputs[:2]) + funding.outputs[0].value
        if (actual != quote or len(people) != (i + 1 if fresh else 2)
                or supplied - paid != bid.fee_sats or bid.fee_sats != 5000
                or child.outputs[2].value != old or sum(o.value for o in child.outputs[3:]) != quote - old):
            raise ValueError(f"BID {i} accounting mismatch")
        h = height + policy.bid_blocks
        if phase(height, h, policy.bid_blocks) != "bid" or phase(h, h + policy.bid_blocks + 1, policy.bid_blocks) != "settle":
            raise ValueError("unexpected reference window")
        if rounds == 64 or i in (1, 2, 8, 16, 32, 64, 128, 256):
            rows.append(dict(round=i, quote=quote, participants=len(people), outputs=len(child.outputs),
                             unsigned_bytes=len(child.serialize()), fee=supplied-paid, assumed_bid=h,
                             first_settle=h + policy.bid_blocks + 1, elapsed_s=round(perf_counter()-started, 3)))
            if i >= 64 and rounds > 64:
                print("fresh" if fresh else "repeat", rows[-1], file=sys.stderr, flush=True)
        parent, old, height = child, quote, h
    return rows

def offer_effect(event, *, term, fee, valid, funded, old_expiry=None, height=None):
    """Required deltas only. The caller supplies the classified transition."""
    if event not in ("listing", "public_first", "holder_first", "raise", "settle"):
        raise ValueError("unknown auction event")
    if not valid or event in ("listing", "raise", "settle"):
        return 0, 0
    if funded < fee:
        raise ValueError("missing first-offer occupancy payment")
    if event == "holder_first" and (height is None or old_expiry is None or height >= old_expiry):
        raise ValueError("unresolved first-offer expiry boundary")
    return term, fee


def listing_preview(policy, lease, live, public_key, start=None, buyout=None):
    """Classify proposed terms for the current fixture output. No signing digest."""
    if not policy.variable_open or (lease.txid_wire(), 0) not in live:
        raise ValueError("expected an unspent v4 fixture Lease")
    old = lease_state(policy, lease.outputs[0])
    if new("ripemd160", sha256(public_key).digest()).digest() != old.owner:
        raise ValueError("listing key differs from current holder")
    if start is None and buyout is None:
        raise ValueError("choose auction, buyout or both")
    for price in (start, buyout):
        if price is not None and (type(price) is not int or not 1 <= price <= MAX_QUOTE):
            raise ValueError("expected a positive fixture offer amount")
    mode = "both" if start is not None and buyout is not None else "buyout" if start is None else "auction"
    terms = dict(profile=policy.deploy_digest.hex(), lease=[lease.txid(), 0], origin=old.round_id.hex(),
                 owner=old.owner.hex(), zone=old.zone.hex(), credits=old.credits,
                 mode=mode, start_sats=start, buyout_sats=buyout, first_offer_blocks=policy.term_blocks)
    raw = json.dumps(terms, sort_keys=True, separators=(",", ":")).encode()
    return dict(terms=terms, preview_sha256=sha256(b"offline/listing-preview/v1\0" + raw).hexdigest(),
                owner_authorized=False, executable=False, status="missing_lease_listing_branch",
                seller_payout_verified=False, payments_applied=False)
