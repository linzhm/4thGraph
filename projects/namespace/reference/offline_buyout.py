"""Only synthetic money.yes v5 fixtures. No wallet or network interface."""
from dataclasses import replace
from struct import pack

from ecdsa import BadSignatureError

from namespace_project._fixture import _key, sign_digest
from namespace_project.direct_fixed_bid import payments, script, tx
from namespace_project.direct_fixed_lease import lease_state, MAX_CREDITS
from namespace_project.direct_fixed_source import MAX_QUOTE
from offline_five import verify_input, vm


def exercise_buyout(policy, lease, price):
    seller = _key(1)
    buyer = _key(2)
    old = lease_state(policy, lease.outputs[0])
    if old.owner != seller[2] or type(price) is not int or not 5 < price <= MAX_QUOTE - 7000:
        raise ValueError("expected fixture seller and a funded price leaving a positive seller output")
    credits = old.credits + policy.renewal_credits
    if credits > MAX_CREDITS:
        raise ValueError("renewal exceeds credit limit")
    payees = policy.prefix_payees[:5]
    shares = [price // 64 + int(price % 64 > i) for i in range(5)]
    net = price - sum(shares)
    fee = 5000
    funding = tx.Transaction((tx.Input(b"B"*32, 0),),
                             (tx.Output(fee, b"\x51"), tx.Output(price + 2000 + fee, b"\x51")))
    original = lease.outputs[0]
    state = original.script[2:131]

    def lock(data):
        return tx.Output(original.value, script.push(data) + b"\xab" + policy.lease_code)

    def payment(value, address):
        return tx.Output(value, payments.p2pkh_lock(address))

    def spend(parent, index, outputs):
        inputs = tx.Input(parent.txid_wire(), 0), tx.Input(funding.txid_wire(), index)
        if original.value + funding.outputs[index].value != sum(o.value for o in outputs) + fee:
            raise ValueError("unbalanced sale")
        return tx.Transaction(inputs, tuple(outputs))

    def checked(parent, candidate, key, intent=b"", signer=None):
        previous = parent.outputs[0]
        image = tx.preimage_forkid(candidate, 0, previous.value, policy.lease_code, 0x41)
        payload = intent + key[1] + sign_digest((signer or key)[0], tx.hash256(image))
        proof = script.push(candidate.inputs[1].outpoint()) + script.push(payload) + script.push(image)
        verify_input(candidate, previous, policy.lease_code, proof)
        return candidate.with_script(0, proof)

    intent = b"\x05" + pack("<Q", price) + bytes(48)
    listed = lock(b"\x05" + state[1:89] + pack("<Q", price) + state[97:])
    listing = spend(lease, 0, [listed])
    signed = checked(lease, listing, seller, intent)
    new_state = state[:33] + buyer[2] + old.zone + pack("<I", credits) + state[89:]
    outputs = [lock(new_state)]
    outputs.extend(payment(value, key) for key, value in zip(payees, shares) if value)
    seller_pos = len(outputs)
    outputs.append(payment(net, old.owner))
    outputs.extend(payment(400, key) for key in payees)
    purchase = spend(signed, 1, outputs)
    delivered = checked(signed, purchase, buyer)
    successor = lease_state(policy, delivered.outputs[0])
    if (successor.owner, successor.zone, successor.round_id, successor.credits) != (buyer[2], old.zone, old.round_id, credits):
        raise ValueError("wrong Lease successor")

    rejected = []
    def reject(label, parent, candidate, key, fields=b""):
        try:
            checked(parent, candidate, key, fields)
        except vm.ScriptError as exc:
            if "EQUALVERIFY" not in str(exc):
                raise
            rejected.append(label)
        else:
            raise ValueError("accepted " + label)

    try:
        checked(lease, listing, seller, intent, signer=buyer)
    except BadSignatureError:
        rejected.append("wrong_signature")
    else:
        raise ValueError("accepted invalid holder signature")
    reject("wrong_seller", lease, listing, buyer, intent)
    reject("changed_price", lease, listing, seller, b"\x05" + pack("<Q", price + 1) + bytes(48))
    for label, output in (
        ("changed_buyer", lock(state[:33] + _key(3)[2] + new_state[53:])),
        ("changed_origin", lock(b"\x03" + bytes(32) + new_state[33:])),
        ("no_extension", lock(new_state[:85] + state[85:])),
    ):
        reject(label, signed, replace(purchase, outputs=(output, *outputs[1:])), buyer)
    for label, i in (("missing_share", 1), ("missing_occupancy", -1), ("missing_seller", seller_pos)):
        altered = outputs.copy()
        altered.pop(i)
        reject(label, signed, replace(purchase, outputs=tuple(altered)), buyer)
    altered = outputs.copy()
    altered[seller_pos] = payment(net - 1, old.owner)
    altered[-1] = payment(401, payees[-1])
    reject("underpaid_seller", signed, replace(purchase, outputs=tuple(altered)), buyer)
    reject("duplicate_lease", signed, replace(purchase, outputs=(*outputs, outputs[0])), buyer)
    return funding, signed, delivered, buyer[1], dict(source=[lease.txid(), 0], listing=signed.txid(), spent_listing=[signed.txid(), 0],
                           delivery=delivered.txid(), price_sats=price, seller_sats=net, shares_sats=shares,
                           occupancy_sats=[400]*5, seller=old.owner.hex(), buyer=buyer[2].hex(),
                           credits_before=old.credits, credits_after=credits, origin=old.round_id.hex(),
                           rejected=rejected, fixture_signatures_only=True, fee_per_step=fee)
