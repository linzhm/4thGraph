"""Only synthetic money.yes v5 fixtures. No wallet or network interface."""
from dataclasses import replace
from struct import pack

from ecdsa import BadSignatureError

from namespace_project._fixture import _key, sign_digest
from namespace_project.direct_fixed_bid import script, tx
from namespace_project.direct_fixed_lease import lease_state
from namespace_project.buyout import lock, payment, prepare_listing, prepare_purchase
from offline_five import verify_input, vm


def fixture_witness(policy, parent, candidate, key, intent=b"", signer=None):
    previous = parent.outputs[0]
    image = tx.preimage_forkid(candidate, 0, previous.value, policy.lease_code, 0x41)
    payload = intent + key[1] + sign_digest((signer or key)[0], tx.hash256(image))
    proof = script.push(candidate.inputs[1].outpoint()) + script.push(payload) + script.push(image)
    return proof


def fixture_spend(policy, parent, candidate, key, intent=b"", signer=None):
    proof = fixture_witness(policy, parent, candidate, key, intent, signer)
    verify_input(candidate, parent.outputs[0], policy.lease_code, proof)
    return candidate.with_script(0, proof)


def exercise_buyout(policy, lease, price):
    seller = _key(1)
    buyer = _key(2)
    old = lease_state(policy, lease.outputs[0])
    fee = 5000
    funding = tx.Transaction((tx.Input(b"B"*32, 0),),
                             (tx.Output(fee, b"\x51"), tx.Output(price + 2000 + fee, b"\x51")))
    original = lease.outputs[0]
    state = original.script[2:131]

    def checked(*args, **kwargs):
        return fixture_spend(policy, *args, **kwargs)

    listing, sale = prepare_listing(policy, lease, price, funding, 0, fee)
    intent = sale.intent()
    signed = checked(lease, listing, seller, intent)
    purchase = prepare_purchase(policy, lease, signed, buyer[2], funding, 1, fee)
    outputs = list(purchase.outputs)
    new_state = outputs[0].script[2:131]
    credits, net, shares = sale.credits, sale.net, sale.shares
    seller_pos = len(outputs) - 6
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
        ("changed_buyer", lock(policy, original, state[:33] + _key(3)[2] + new_state[53:])),
        ("changed_origin", lock(policy, original, b"\x03" + bytes(32) + new_state[33:])),
        ("no_extension", lock(policy, original, new_state[:85] + state[85:])),
    ):
        reject(label, signed, replace(purchase, outputs=(output, *outputs[1:])), buyer)
    for label, i in (("missing_share", 1), ("missing_occupancy", -1), ("missing_seller", seller_pos)):
        altered = outputs.copy()
        altered.pop(i)
        reject(label, signed, replace(purchase, outputs=tuple(altered)), buyer)
    altered = outputs.copy()
    altered[seller_pos] = payment(net - 1, old.owner)
    altered[-1] = payment(401, policy.prefix_payees[4])
    reject("underpaid_seller", signed, replace(purchase, outputs=tuple(altered)), buyer)
    reject("duplicate_lease", signed, replace(purchase, outputs=(*outputs, outputs[0])), buyer)
    return funding, signed, delivered, buyer[1], dict(source=[lease.txid(), 0], listing=signed.txid(), spent_listing=[signed.txid(), 0],
                           delivery=delivered.txid(), price_sats=price, seller_sats=net, shares_sats=shares,
                           occupancy_sats=[400]*5, seller=old.owner.hex(), buyer=buyer[2].hex(),
                           credits_before=old.credits, credits_after=credits, origin=old.round_id.hex(),
                           rejected=rejected, fixture_signatures_only=True, fee_per_step=fee)
