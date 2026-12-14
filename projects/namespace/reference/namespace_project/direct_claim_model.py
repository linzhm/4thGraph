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


def preview_step(policy, previous_raw, *, action, assumed, delay_seconds, elapsed_seconds=None, **construction):
    """Evaluate next-block inclusion only. Return no transaction or signing material."""
    if action not in ("bid", "settle", "observe", "reopen"):
        raise ValueError("unknown auction action")
    if type(delay_seconds) is not int or delay_seconds < 1:
        raise ValueError("explicit positive reopen delay required")
    report = {"scope": "offline_model", "enforced": False, "execution": "unavailable", "action": action}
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
    report.update(binding, next_height=next_height, first_claim=first_claim,
                  fixed_gate=gate, pair_txid=assumed.txid)
    if next_height < first_claim:
        phase = "bidding"
    elif type(elapsed_seconds) is not int or elapsed_seconds < 0:
        return dict(report, outcome="insufficient_evidence")
    elif elapsed_seconds >= delay_seconds:
        phase = "delivery_or_reopen"
    else:
        phase = "exclusive_claim"
    report.update(phase=phase)
    if action == "observe":
        return dict(report, outcome="unchanged")
    if action == "reopen":
        if phase != "delivery_or_reopen":
            return dict(report, outcome="outside_phase")
        return dict(report, outcome="model_only_reopen",
                    projection_id=reopen_projection(policy, previous).txid())
    if (action == "bid") != (phase == "bidding"):
        return dict(report, outcome="outside_phase")

    if action == "bid":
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


def reopen_projection(policy, parent):
    """Test-only layout for costing the next BID. No valid REOPEN lock or witness."""
    _pair_state(parent, policy)
    return tx.Transaction(tuple(tx.Input(parent.txid_wire(), i) for i in (0, 1)),
                          parent.outputs[:2])


def preview_resumed_bid(policy, original, *, race, confirmed_projection, **construction):
    """Model a separate payment only after the assumed REOPEN won both inputs."""
    projection = reopen_projection(policy, original)
    report = dict(scope="offline_model", execution="unavailable", enforced=False)
    if (race.get("outcome") != "model_only_reopen" or race.get("projection_id") != projection.txid()
            or confirmed_projection != projection.txid()):
        return dict(report, outcome="insufficient_evidence")
    bid = prepare_bid(policy, projection.serialize(), **construction)
    return dict(report, outcome="projected_bid", successor=_commitment(policy, bid.transaction)[2],
                unsigned_bid_sha256=sha256(bid.transaction.serialize()).hexdigest())


def lease_choices(policy, previous, *, live_txid, beyond_grace):
    """Hypothetical eligible actions on the actual Lease vout 0, never authorization."""
    from .direct_fixed_lease import lease_state

    report = dict(scope="offline_model", execution="unavailable", actions=())
    if live_txid != previous.txid() or type(beyond_grace) is not bool or not previous.outputs:
        return dict(report, outcome="insufficient_evidence")
    lease_state(policy, previous.outputs[0])
    return dict(report, outcome="model_only", outpoint=(live_txid, 0),
                actions=("renew", "open") if beyond_grace else ("renew",))
