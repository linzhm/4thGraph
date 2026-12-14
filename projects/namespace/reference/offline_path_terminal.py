"""Replay only offline v9 Free -> OPEN -> SETTLE -> TRANSFER from a checked Path."""
from build_direct_fixed import build
from namespace_project.direct_fixed_bid import _pair_state, artifacts, tx
from namespace_project.direct_fixed_delivery import prepare_open, prepare_settle
from namespace_project.direct_fixed_lease import lease_candidate, lease_state
from namespace_project.direct_fixed_wasm import DirectAuctionWasm
from offline_five import verify_input

FEES = dict(min_fee_sats=5000, max_fee_sats=5000)


def sponsor(previous, amount):
    seed = tx.hash256(tx.Input(previous.txid_wire(), 0).outpoint())
    return tx.Transaction((tx.Input(seed, 0),), (tx.Output(amount+5000, b"\x51"),))


def witnessed(policy, parent, prepared):
    candidate = prepared.transaction
    for i, witness in enumerate(prepared.covenant_script_sigs):
        verify_input(candidate, parent.outputs[i], policy.auction_code, witness, i)
        candidate = candidate.with_script(i, witness)
    return candidate


def opening(policy, free, builder, bidder, zone, quote, gate):
    funds = sponsor(free, quote)
    prepared = builder(policy, free.serialize(), 0, funds.serialize(), 0, bidder=bidder,
                       zone=zone, opening_sats=quote, gate_height=gate, **FEES)
    return witnessed(policy, free, prepared)


def plan_open(project, package, deploy, policy, free, args):
    digest = build(project.parents[1], package, deploy=deploy)["package"]["sha256"]
    auction = DirectAuctionWasm(package / "manifest.json", digest)
    return opening(policy, free, auction.construct_open, bytes.fromhex(args.bidder),
                   bytes.fromhex(args.zone), args.quote, args.gate)


def replay(policy, role, parent, raw):
    if role == "free":
        state, quote, gate = _pair_state(raw, policy)
        expected = opening(policy, parent, prepare_open, state[33:53], state[53:85], quote, gate)
        result = "opened"
    elif role == "opened":
        prepared = prepare_settle(policy, parent.serialize(), sponsor(parent, 0).serialize(), 0, **FEES)
        expected = witnessed(policy, parent, prepared)
        result = "lease"
    else:
        new = lease_state(policy, raw.outputs[0])
        candidate = lease_candidate(policy, parent.serialize(), sponsor(parent, policy.transfer_occupancy).serialize(),
                                    0, action="transfer", owner=new.owner, zone=new.zone, credits=new.credits)
        witness = raw.inputs[0].script
        if not witness or any(op["op"] != "PUSH" for op in artifacts.script_listing(witness)):
            raise ValueError("expected transfer witness")
        expected = candidate.with_script(0, witness)
        verify_input(expected, parent.outputs[0], policy.lease_code, witness)
        result = "lease"
    if raw != expected:
        raise ValueError("terminal transaction differs from approved spend")
    return result
