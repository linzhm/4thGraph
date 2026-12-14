"""Offline #378 model. No chain authentication, signing, or spend authorization."""

from dataclasses import dataclass
from hashlib import sha256

from .direct_fixed_bid import _pair_state, prepare_bid, tx
from .direct_fixed_delivery import _lease_output, prepare_open, prepare_settle


@dataclass(frozen=True)
class AssumedPair:
    """Hypothetical selected-chain facts, never a proof or a live view."""

    txid: str
    confirmed_height: int
    tip_height: int
    unspent: tuple[bool, bool]


def _commitment(policy, pair):
    state, quote, gate = _pair_state(pair, policy)
    lease = _lease_output(policy, state[1:85])
    return lease, gate, {
        "round_id": state[1:33].hex(), "table_sha256": state[97:129].hex(),
        "winner": state[33:53].hex(), "quote_sats": quote,
        "lease_output_sha256": sha256(lease.serialize()).hexdigest(),
    }


def preview_open(policy, *args, **kwargs):
    """Derive the exact future output from the unsigned OPEN pair."""
    opened = prepare_open(policy, *args, **kwargs)
    return {"scope": "offline_model", "enforced": False,
            **_commitment(policy, opened.transaction)[2]}


def preview_step(policy, previous_raw, *, action, assumed, claim_blocks, **construction):
    """Evaluate next-block inclusion only. Return no transaction or signing material."""
    if action not in ("bid", "settle", "observe"):
        raise ValueError("expected bid, settle or observe")
    if type(claim_blocks) is not int or claim_blocks < 1:
        raise ValueError("explicit positive claim duration required")
    report = {"scope": "offline_model", "enforced": False, "action": action}
    previous = tx.Transaction.parse(previous_raw)
    if (type(assumed) is not AssumedPair or assumed.txid != previous.txid()
            or type(assumed.confirmed_height) is not int or type(assumed.tip_height) is not int
            or not 0 <= assumed.confirmed_height <= assumed.tip_height
            or type(assumed.unspent) is not tuple or len(assumed.unspent) != 2
            or any(value is not True for value in assumed.unspent)):
        return dict(report, outcome="insufficient_evidence")

    lease, gate, binding = _commitment(policy, previous)
    next_height = assumed.tip_height + 1
    first_claim = assumed.confirmed_height + 4
    reopen = first_claim + claim_blocks
    report.update(binding, next_height=next_height, first_claim=first_claim,
                  reopen=reopen, fixed_gate=gate)
    if next_height >= reopen:
        phase = "reopened"
    elif next_height < first_claim:
        phase = "bidding"
    else:
        phase = "exclusive_claim"
    report.update(phase=phase, pair_txid=assumed.txid)
    if action == "observe":
        return dict(report, outcome="unchanged")
    if action == "settle" and phase == "reopened":
        return dict(report, outcome="claim_expired")
    if (action == "settle") != (phase == "exclusive_claim"):
        return dict(report, outcome="outside_phase")

    if action == "bid":
        # Expiry leaves the pair intact. The ordinary builder checks its committed table.
        bid = prepare_bid(policy, previous_raw, **construction)
        report["successor"] = _commitment(policy, bid.transaction)[2]
        report["unsigned_bid_sha256"] = sha256(bid.transaction.serialize()).hexdigest()
        # A prepared transaction never advances H. Re-evaluate from its actual confirmation.
    else:
        settlement = prepare_settle(policy, previous_raw, **construction)
        if settlement.transaction.outputs != (lease,):
            raise ValueError("delivery differs from the committed Lease")
        if settlement.transaction.locktime >= next_height:
            return dict(report, outcome="legacy_gate_conflict")
    return dict(report, outcome="unsigned_template_matches")
