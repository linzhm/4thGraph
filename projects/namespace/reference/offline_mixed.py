"""One secondary BID, no escrow. Isolated v6/v7 money.yes vector only."""
from dataclasses import replace
from struct import pack

from namespace_project._fixture import _key
from namespace_project.buyout import terms, lock, payment, spend
from namespace_project.direct_fixed_bid import script, tx
from namespace_project.direct_fixed_lease import lease_state
from offline_buyout import fixture_spend
from offline_five import verify_input, vm


def exercise_mixed(policy, lease, start, price, live, advance, *, market=False):
    seller, leader, buyer = _key(1), _key(3), _key(2)
    original = lease.outputs[0]
    old = lease_state(policy, original)
    first, final = terms(policy, old, start), terms(policy, old, price)
    if price < start + (start + 15) // 16:
        raise ValueError("demo requires room for a qualifying raise")
    payees = policy.prefix_payees[:5]
    topups = tuple(b - a for a, b in zip(first.shares, final.shares, strict=True))
    residual = price - start - sum(topups)
    initial_view = live.copy()
    fee = 5000
    gate = 124  # absolute fixture gate, assuming first BID at 120
    funding = tx.Transaction((tx.Input(b"M"*32, 0),), tuple(tx.Output(n+fee, b"\x51")
                             for n in (0, start+2000, price, price+2000, 0)))
    live.update((funding.txid_wire(), i) for i in range(len(funding.outputs)))
    state = original.script[2:131]
    tail = pack("<QI", start, gate)
    listed = b"\x06" + state[1:89] + pack("<Q", price) + state[97:] + tail
    intent = b"\x06" + pack("<Q", price) + tail + bytes(36)
    listing = fixture_spend(policy, lease, spend(lease, funding, 0, [lock(policy, original, listed)], fee),
                            seller, intent)
    advance(live, listing)

    def shares(values):
        return [payment(v, k) for k, v in zip(payees, values, strict=True) if v]

    def initial(successor, sale):
        return [lock(policy, original, successor), *shares(sale.shares), payment(sale.net, old.owner),
                *(payment(400, k) for k in payees)]

    def delivered(key):
        return state[:33] + key[2] + old.zone + pack("<I", first.credits) + state[89:]

    # A genuine alternative valid only while the initial listing is unspent.
    direct = fixture_spend(policy, listing, spend(listing, funding, 3, initial(delivered(buyer), final), fee), buyer)
    advance(live.copy(), direct)
    high = b"\x07" + delivered(leader)[1:89] + listed[89:]
    if market:
        high += old.owner
    bid = fixture_spend(policy, listing, spend(listing, funding, 1, initial(high, first), fee), leader, b"\x01")
    advance(live, bid)

    def conflict(other):
        try:
            advance(live.copy(), other)
        except ValueError as exc:
            if str(exc) == "missing or spent fixture input" and (funding.txid_wire(), other.inputs[1].vout) in live:
                return
            raise
        raise ValueError("spent fixture outpoint reused")

    conflict(direct)
    # Alternative SETTLE shares the latest outpoint with BUYOUT.
    settle = spend(bid, funding, 4, [lock(policy, original, delivered(leader))], fee)
    settle = replace(settle, locktime=gate-1, inputs=(replace(settle.inputs[0], sequence=0xfffffffe), settle.inputs[1]))
    image = tx.preimage_forkid(settle, 0, original.value, policy.lease_code, 0x41)
    proof = script.push(settle.inputs[1].outpoint()) + script.push(b"") + script.push(image)
    verify_input(settle, bid.outputs[0], policy.lease_code, proof)
    advance(live.copy(), settle)

    outputs = [lock(policy, original, delivered(buyer)), payment(start, leader[2]), *shares(topups)]
    if residual:
        outputs.append(payment(residual, old.owner if market else leader[2]))
    purchase = spend(bid, funding, 2, outputs, fee)
    taken = fixture_spend(policy, bid, purchase, buyer)
    advance(live, taken)
    conflict(settle)

    def reject(parent, candidate, actor, fields=b""):
        try:
            fixture_spend(policy, parent, candidate, actor, fields)
        except vm.ScriptError as exc:
            if "EQUALVERIFY" in str(exc):
                return
            raise
        raise ValueError("invalid mixed outputs accepted")

    # A seller cannot manufacture a paid high state by shorting a slot.
    unsigned_bid = bid.with_script(0, b"")
    initial_short = list(bid.outputs)
    initial_short.pop(1)
    initial_short[5] = payment(first.net + first.shares[0], old.owner)
    reject(listing, replace(unsigned_bid, outputs=tuple(initial_short)), leader, b"\x01")
    # Re-sign the post-BID distribution against the original listing.
    reject(listing, spend(listing, funding, 2, outputs, fee), buyer)
    doubled = replace(purchase, outputs=(*outputs, payment(start, leader[2])))
    reject(bid, doubled, buyer)
    # Keep total constant: redirect one share to the compensated leader.
    if sum(topups):
        short = outputs.copy()
        missing = short.pop(2)
        short[1] = payment(start + missing.value, leader[2])
        reject(bid, replace(purchase, outputs=tuple(short)), buyer)
    reject(bid, replace(purchase, outputs=(*outputs, outputs[0])), buyer)
    reject(bid, replace(purchase, outputs=(lock(policy, original, delivered(leader)), *outputs[1:])), buyer)
    reject(bid, replace(purchase, outputs=(original, *outputs[1:])), buyer)
    reject(listing, replace(bid.with_script(0, b""), outputs=bid.outputs[:-1]), leader, b"\x01")
    extra = {}
    if market:
        if first.net + residual != final.net or residual <= 0:
            raise ValueError("fixture requires a positive seller top-up")
        reject(bid, replace(purchase, outputs=(*outputs[:-1], payment(residual, leader[2]))), buyer)
        altered = replace(unsigned_bid, outputs=(lock(policy, original, high[:-20] + leader[2]), *bid.outputs[1:]))
        reject(listing, altered, leader, b"\x01")
        extra.update(seller_topup=residual, seller_total=final.net, leader_reward_rejected=True,
                     changed_seller_rejected=True,
                     cancel_only=check_cancel(policy, lease, price, initial_view, advance, listing, bid))
    return taken, buyer[1], dict(source=[lease.txid(), 0], listing=listing.txid(), first_bid=bid.txid(),
        spent_high=[bid.txid(), 0], delivery=taken.txid(), start_sats=start, price_sats=price,
        seller_at_bid=first.net, shares_at_bid=first.shares, topups=topups, compensation=start,
        reward=0 if market else residual, **extra, occupancy_at_bid=2000, occupancy_at_buyout=0, fee_per_step=fee,
        credits_before=old.credits, credits_after=lease_state(policy, taken.outputs[0]).credits,
        origin=old.round_id.hex(), buyer=buyer[2].hex(), seller=old.owner.hex(), fixture_signatures_only=True,
        direct_conflict=True, settle_conflict=True, assumed_bid=120, absolute_gate=gate, cutoff_enforced=False,
        initial_short_rejected=True, stale_distribution_rejected=True, duplicate_compensation_rejected=True,
        missing_topup_rejected=bool(sum(topups)))


def check_cancel(policy, lease, price, live, advance, mixed, bid):
    from namespace_project.buyout import CANCEL_INTENT, prepare_cancel, prepare_listing, prepare_purchase
    seller, buyer = _key(1), _key(2)
    fee = 5000
    funds = tx.Transaction((tx.Input(b"C"*32, 0),), tuple(tx.Output(n, b"\x51")
                           for n in (fee, fee, price+2000+fee)))
    view = live.copy()
    view.update((funds.txid_wire(), i) for i in range(3))
    candidate, sale = prepare_listing(policy, lease, price, funds, 0, fee)
    listing = fixture_spend(policy, lease, candidate, seller, sale.intent())
    advance(view, listing)
    cancel = prepare_cancel(policy, lease, listing, funds, 1, fee)
    restored = fixture_spend(policy, listing, cancel, seller, CANCEL_INTENT)
    purchase = prepare_purchase(policy, lease, listing, buyer[2], funds, 2, fee)
    bought = fixture_spend(policy, listing, purchase, buyer)
    if restored.outputs != (lease.outputs[0],):
        raise ValueError("cancellation changed Lease")
    for first, second in ((restored, bought), (bought, restored)):
        branch = view.copy()
        advance(branch, first)
        try:
            advance(branch, second)
        except ValueError as exc:
            if str(exc) == "missing or spent fixture input":
                continue
            raise
        raise ValueError("reused listing")
    image = tx.preimage_forkid(cancel, 0, listing.outputs[0].value, policy.lease_code, 0x41)
    unsigned = script.push(cancel.inputs[1].outpoint()) + script.push(CANCEL_INTENT + seller[1]) + script.push(image)
    try:
        verify_input(cancel, listing.outputs[0], policy.lease_code, unsigned)
    except vm.ScriptError:
        pass
    else:
        raise ValueError("unsigned CANCEL accepted")
    for parent, actor, outputs in ((listing, buyer, cancel.outputs), (listing, seller, purchase.outputs[:1]),
                                   (mixed, seller, cancel.outputs), (bid, seller, cancel.outputs)):
        invalid = spend(parent, funds, 1, outputs, fee)
        try:
            fixture_spend(policy, parent, invalid, actor, CANCEL_INTENT)
        except vm.ScriptError:
            continue
        raise ValueError("accepted invalid cancellation")
    return dict(listing=listing.txid(), cancel=restored.txid(), alternative_buyout=bought.txid(),
                exact_lease_restored=True, conflicts_both_orders=True, non_owner_rejected=True, unsigned_rejected=True,
                changed_lease_rejected=True, mixed_cancel_rejected=True)
