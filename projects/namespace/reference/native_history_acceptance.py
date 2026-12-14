"""Offline signed native lineage for #486. No history verifier or node verdict."""
from dataclasses import replace
from hashlib import sha256
import json

from check_history_input import (
    BUYER, ENGINE, SOURCE_PIN, chain_metadata, context, lease_state, outpoint,
    compile_path, free_output, replay, require, script, source, sponsor, statement, tx,
)
from namespace_project._fixture import _key, sign_digest
from namespace_project.direct_fixed_bid import SIGHASH, prepare_bid
from namespace_project.direct_fixed_delivery import _prepare, prepare_settle
from namespace_project.path import ALPHABET
from namespace_project.direct_fixed_lease import RENEWAL_CREDITS, prepare_lease


def endpoint(prefix, previous, spend):
    """Backend input from actual vin[0] and its referenced output, before execution."""
    require(spend.inputs[0].outpoint() == outpoint(previous), "wrong native prevout")
    return statement(prefix, previous)


def witness(prepared, candidate, policy, head, key):
    # Recompute ALL even for invalid output tests. Never reuse a stale signature.
    preimage = tx.preimage_forkid(candidate, 0, head.outputs[0].value, policy.lease_code, SIGHASH)
    signed = replace(prepared, transaction=candidate, _owner_preimage=preimage,
                     owner_digest=tx.hash256(preimage))
    return signed.assemble(lambda *args: sign_digest(key, args[-1]), sponsor)


def duplicate(candidate, root):
    # Pay for a second Lease without changing the fee or depending on an
    # insufficient-funds rejection. This sponsor belongs only to the control.
    extra = candidate.outputs[0]
    index = candidate.inputs[-1].vout
    funding = list(root.outputs)
    funding[index] = replace(funding[index], value=funding[index].value + extra.value)
    parent = replace(root, outputs=tuple(funding))
    inputs = candidate.inputs[:-1] + (tx.Input(parent.txid_wire(), index),)
    return replace(candidate, inputs=inputs, outputs=candidate.outputs + (extra,)), parent


def auction(policy, issuance):
    # Reuse the pinned OPEN, replacing only the no-bid settlement branch.
    return auction_from_open(policy, issuance[0], issuance[-2])


def auction_from_open(policy, root, opened):
    records = bid_history(policy, root, opened)
    opened = records[-1]
    settled = prepare_settle(policy, opened.serialize(), root.serialize(), 4,
                             min_fee_sats=5000, max_fee_sats=5000).assemble(sponsor)
    replay(settled, (opened, root))
    return records, settled


def bid_history(policy, root, opened, *, gated_v8=False):
    opener = _key(1)[2]
    quote = policy.price_floor
    table = opener + quote.to_bytes(8, "little")
    records = []
    for bidder in (BUYER, opener):
        quote += (quote + 15) // 16
        funding = tx.Transaction((tx.Input(sha256(opened.txid_wire()).digest(), 0),),
                                 (tx.Output(quote + 5000, root.outputs[1].script),))
        bid = prepare_bid(policy, opened.serialize(), funding.serialize(), 0, table,
                          bidder=bidder, zone=sha256(bidder).digest(), quote=quote,
                          prefix_payees=policy.prefix_payees, gated_v8=gated_v8, min_fee_sats=5000, max_fee_sats=5000)
        left, right = bid.covenant_script_sigs
        child = bid.transaction.with_script(0, left).with_script(1, right).with_script(2, sponsor())
        replay(child, (opened, funding))
        records.extend((funding, child))
        opened, table = child, bid.successor_table
    return records


def issuance_controls(policy, issuance, last_bid):
    root, _, allocation, _, settled = issuance
    # Consume the updated parent for "a", attempting the same "b" expansion.
    path = compile_path(free_output(policy))
    fresh = tx.Transaction((tx.Input(sha256(b"repeat").digest(), 0),), (root.outputs[1],))
    inputs = (tx.Input(allocation.txid_wire(), 1), tx.Input(fresh.txid_wire(), 0))
    repeat = tx.Transaction(inputs, allocation.outputs)
    image = tx.preimage_forkid(repeat, 0, allocation.outputs[1].value, path.code, SIGHASH)
    witness = (script.push(inputs[1].outpoint()) + script.number(ALPHABET.index(b"b"))
               + script.push(path.free_output.serialize()) + script.push(image))
    replay(repeat.with_script(0, witness).with_script(1, sponsor()), (allocation, fresh), reject=True)
    double, funding = duplicate(settled, root)
    coin = funding.outputs[double.inputs[-1].vout]
    sigs, _, _, _ = _prepare(policy, double, last_bid, funding, coin, (b"", b""), 5000)[1:]
    replay(double.with_script(0, sigs[0]).with_script(1, sigs[1]).with_script(2, sponsor()),
           (last_bid, funding), reject=True)


def lineage():
    require(chain_metadata() == {"version": "0.14.0", "commit": ENGINE}, "wrong evaluator")
    name = "ab"
    policy, issuance = source(name)
    require(sha256(b"".join(t.serialize() for t in issuance)).hexdigest() == SOURCE_PIN, "source")
    original = issuance[:-1]
    bids, settled = auction(policy, issuance)
    # #487 context uses fixed positions for allocation and delivery.
    issuance = original + [settled]
    issuance_controls(policy, issuance, bids[-1])
    root, head = issuance[0], issuance[-1]
    _, other = source("ac")
    _, ac_delivery = auction(policy, other)
    other = other[:-1] + [ac_delivery]
    steps, statements = [], []
    for depth, action in enumerate(("update", "transfer", "renew")):
        state = lease_state(policy, head.outputs[0])
        key, public, _ = _key(2 if action == "renew" else 1)
        prepared = prepare_lease(
            policy, head.serialize(), root.serialize(), len(name) + 3 + depth,
            action=action, owner=BUYER if action == "transfer" else state.owner,
            zone=sha256(b"updated").digest() if action == "update" else state.zone,
            credits=state.credits + (RENEWAL_CREDITS if action == "renew" else 0),
            owner_public_key=public, min_fee_sats=5000, max_fee_sats=5000,
        )
        candidate = prepared.transaction
        signed = witness(prepared, candidate, policy, head, key)
        prefix = context(policy, name, issuance, depth)
        current = endpoint(prefix, head, signed)
        replay(signed, (head, root))
        # The same prior state and correct ALL authorization cannot justify
        # ordinary outputs that violate the original covenant.
        invalid = [(replace(candidate.outputs[0], value=candidate.outputs[0].value - 1),)
                   + candidate.outputs[1:]]
        if action == "renew":
            invalid.append(candidate.outputs[:1])
        for outputs in invalid:
            bad = witness(prepared, replace(candidate, outputs=outputs), policy, head, key)
            require(endpoint(prefix, head, bad) == current, "changed history")
            replay(bad, (head, root), reject=True)
        double, funding = duplicate(candidate, root)
        replay(witness(prepared, double, policy, head, key), (head, funding), reject=True)
        if depth == 0:
            require(statement(context(policy, "ac", issuance, depth), head) != current, "wrong name")
            require(statement(context(policy, "ac", other, depth), ac_delivery) != current, "other issuance")
            wrong_root = [replace(root, locktime=1), *issuance[1:]]
            require(statement(context(policy, name, wrong_root, depth), head) != current, "wrong root")
            # An independently funded alternative UPDATE is a valid fork of
            # this fixture, not a second input in the accepted graph.
            alt_funding = tx.Transaction((tx.Input(sha256(b"alternate").digest(), 0),),
                                         (root.outputs[candidate.inputs[1].vout],))
            alt_tx = replace(candidate, inputs=(candidate.inputs[0], tx.Input(alt_funding.txid_wire(), 0)))
            alternate = witness(prepared, alt_tx, policy, head, key)
            replay(alternate, (head, alt_funding))
        else:
            if depth == 1:
                alt_tx = replace(candidate, inputs=(tx.Input(alternate.txid_wire(), 0), candidate.inputs[1]))
                alt_spend = witness(prepared, alt_tx, policy, alternate, key)
                replay(alt_spend, (alternate, root))
                alt_statement = endpoint(prefix, alternate, alt_spend)
                require(alt_statement[68:] == current[68:] and alt_statement[32:68] != current[32:68],
                        "same-state different-prevout control failed")
            require(current[32:68] != statements[-1][32:68], "stale outpoint")
            stale = replace(signed, inputs=(steps[-1].inputs[0], signed.inputs[1]))
            try:
                endpoint(prefix, head, stale)
            except ValueError as error:
                require(str(error) == "wrong native prevout", "unexpected mismatch")
            else:
                raise AssertionError("accepted stale native input")
        statements.append(current)
        steps.append(signed)
        head = signed
    statements.append(statement(context(policy, name, issuance, len(steps)), head))
    graph = original + bids + [settled]
    require(sha256(b"".join(t.serialize() for t in graph)).hexdigest() ==
            "8fa46b3b2a6abb1f9c7b0a4c680b2b72c99b35016507279460193dd8e213a19a", "auction graph drift")
    # Check all internal edges, including funding and both auction roles.
    # Independent synthetic funding leaves have no claimed chain provenance.
    available = set()
    for index, transaction in enumerate(graph + steps):
        if index not in (0, 4, 6):
            for vin in transaction.inputs:
                require(vin.outpoint() in available, "missing or reused graph input")
                available.remove(vin.outpoint())
        for slot in range(len(transaction.outputs)):
            available.add(tx.Input(transaction.txid_wire(), slot).outpoint())
    return dict(name=name, domain=policy.domain.hex(), source_sha256=sha256(b"".join(t.serialize() for t in graph)).hexdigest(),
                source_wire=[t.serialize().hex() for t in graph],
                signed_steps_wire=[t.serialize().hex() for t in steps],
                heads=[dict(depth=i, native_statement=s.hex()) for i, s in enumerate(statements)],
                native_replay="accepted_without_history_proof", recursive_proof="absent", node="not_run")


if __name__ == "__main__":
    print(json.dumps(lineage(), sort_keys=True))
