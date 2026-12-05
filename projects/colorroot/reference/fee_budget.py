"""Account for authenticated ColorRoot transaction amounts in BSV satoshis."""

from dataclasses import dataclass

from fourthgraph.bsv.transaction import MAX_MONEY


CARRIER_SATS = 1_000


@dataclass(frozen=True)
class FeeBudget:
    fee_sats: int
    sponsor_input_sats: int
    sponsor_change_sats: int
    carrier_topup_sats: int
    carrier_refund_sats: int
    auxiliary_net_sats: int


def _sats(value, role):
    if type(value) is not int or not 0 <= value <= MAX_MONEY:
        raise ValueError(f"invalid satoshi amount for {role}")
    return value


def _total(values, role):
    return _sats(sum(_sats(value, role) for value in values), f"total {role}")


def plan_fee_budget(token_input_sats, token_output_sats, sponsor_input_sats, *, fee_sats,
                    auxiliary_input_sats=(), auxiliary_output_sats=()):
    """Compute sponsor change and carrier refund amounts for settled roles.

    Each amount belongs to an actual role checked by the caller. Auxiliary
    refunds belong in ``auxiliary_output_sats`` so that auxiliary balances fund
    their own outputs or require additional sponsor funding. A zero change or
    refund amount means that role is absent from the output vector.
    """
    token_input_sats = tuple(token_input_sats)
    token_output_sats = tuple(token_output_sats)
    if any(type(value) is not int or value != CARRIER_SATS
           for values in (token_input_sats, token_output_sats) for value in values):
        raise ValueError(f"every token carrier must hold {CARRIER_SATS} satoshis")
    sponsor = _sats(sponsor_input_sats, "sponsor input")
    if sponsor == 0:
        raise ValueError("sponsor input must hold positive satoshis")
    fee = _sats(fee_sats, "miner fee")
    auxiliary_in = _total(auxiliary_input_sats, "auxiliary inputs")
    auxiliary_out = _total(auxiliary_output_sats, "auxiliary outputs")
    auxiliary_net = auxiliary_out - auxiliary_in
    if auxiliary_net < 0:
        raise ValueError("auxiliary satoshis must be retained or explicitly refunded")

    token_in = len(token_input_sats) * CARRIER_SATS
    token_out = len(token_output_sats) * CARRIER_SATS
    _sats(token_in + sponsor + auxiliary_in, "total transaction inputs")
    topup = max(token_out - token_in, 0)
    refund = max(token_in - token_out, 0)
    change = sponsor - fee - topup - auxiliary_net
    if change < 0:
        raise ValueError("sponsor input cannot cover the miner fee and satoshi top-ups")
    return FeeBudget(fee, sponsor, change, topup, refund, auxiliary_net)


def check_fee_budget(token_input_sats, token_output_sats, sponsor_input_sats, *,
                     sponsor_change_sats, carrier_refund_sats, auxiliary_input_sats=(),
                     auxiliary_output_sats=(), expected_fee_sats=None):
    """Check amounts from actual outputs and return their reconciled fee budget."""
    token_input_sats = tuple(token_input_sats)
    token_output_sats = tuple(token_output_sats)
    auxiliary_input_sats = tuple(auxiliary_input_sats)
    auxiliary_output_sats = tuple(auxiliary_output_sats)
    total_in = _total((*token_input_sats, sponsor_input_sats, *auxiliary_input_sats), "transaction inputs")
    total_out = _total((*token_output_sats, sponsor_change_sats, carrier_refund_sats, *auxiliary_output_sats),
                       "transaction outputs")
    fee = _sats(total_in - total_out, "miner fee")
    budget = plan_fee_budget(token_input_sats, token_output_sats, sponsor_input_sats, fee_sats=fee,
                             auxiliary_input_sats=auxiliary_input_sats, auxiliary_output_sats=auxiliary_output_sats)
    if carrier_refund_sats != budget.carrier_refund_sats:
        raise ValueError("carrier refund must equal the full released carrier amount")
    if expected_fee_sats is not None and fee != _sats(expected_fee_sats, "expected miner fee"):
        raise ValueError("actual miner fee differs from the approved fee")
    return budget
