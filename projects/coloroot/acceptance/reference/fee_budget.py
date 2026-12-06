"""Account for authenticated ColorRoot transaction amounts in BSV satoshis."""

from dataclasses import dataclass

from fourthgraph.bsv.transaction import MAX_MONEY


@dataclass(frozen=True)
class FeeBudget:
    fee_sats: int
    sponsor_input_sats: int
    sponsor_change_sats: int
    auxiliary_net_sats: int


def _sats(value, role):
    if type(value) is not int or not 0 <= value <= MAX_MONEY:
        raise ValueError(f"invalid satoshi amount for {role}")
    return value


def _total(values, role):
    return _sats(sum(_sats(value, role) for value in values), f"total {role}")


def plan_fee_budget(colored_input_sats, colored_output_sats, sponsor_input_sats, *, fee_sats,
                    issuer_input_sats=0, issuer_change_sats=0,
                    auxiliary_input_sats=(), auxiliary_output_sats=()):
    """Compute change from the ordinary sponsor's actual satoshi budget.

    The caller authenticates input and output roles. At issuance, the issuer
    input funds the entire colored value plus any ordinary issuer change.
    Auxiliary refunds belong in ``auxiliary_output_sats``.
    """
    colored_in = _total(colored_input_sats, "colored inputs")
    colored_out = _total(colored_output_sats, "colored outputs")
    issuer_in = _sats(issuer_input_sats, "issuance anchor")
    issuer_change = _sats(issuer_change_sats, "issuer change")
    if issuer_in:
        if colored_in or issuer_in != colored_out + issuer_change:
            raise ValueError("issuance anchor must fund the colored output and issuer change exactly")
    elif issuer_change or colored_in != colored_out:
        raise ValueError("colored input and output satoshi totals must match")

    sponsor = _sats(sponsor_input_sats, "sponsor input")
    if sponsor == 0:
        raise ValueError("sponsor input must hold positive satoshis")
    fee = _sats(fee_sats, "miner fee")
    auxiliary_in = _total(auxiliary_input_sats, "auxiliary inputs")
    auxiliary_out = _total(auxiliary_output_sats, "auxiliary outputs")
    auxiliary_net = auxiliary_out - auxiliary_in
    if auxiliary_net < 0:
        raise ValueError("auxiliary satoshis must be retained or explicitly refunded")

    _sats(colored_in + issuer_in + sponsor + auxiliary_in, "total transaction inputs")
    change = sponsor - fee - auxiliary_net
    if change < 0:
        raise ValueError("sponsor input cannot cover the miner fee and auxiliary funding")
    return FeeBudget(fee, sponsor, change, auxiliary_net)


def check_fee_budget(colored_input_sats, colored_output_sats, sponsor_input_sats, *,
                     sponsor_change_sats, issuer_input_sats=0, issuer_change_sats=0,
                     auxiliary_input_sats=(), auxiliary_output_sats=(), expected_fee_sats=None):
    """Check amounts from actual outputs and return their reconciled fee budget."""
    colored_input_sats = tuple(colored_input_sats)
    colored_output_sats = tuple(colored_output_sats)
    auxiliary_input_sats = tuple(auxiliary_input_sats)
    auxiliary_output_sats = tuple(auxiliary_output_sats)
    total_in = _total((*colored_input_sats, issuer_input_sats, sponsor_input_sats, *auxiliary_input_sats),
                      "transaction inputs")
    total_out = _total((*colored_output_sats, issuer_change_sats, sponsor_change_sats, *auxiliary_output_sats),
                       "transaction outputs")
    fee = _sats(total_in - total_out, "miner fee")
    budget = plan_fee_budget(colored_input_sats, colored_output_sats, sponsor_input_sats, fee_sats=fee,
                             issuer_input_sats=issuer_input_sats, issuer_change_sats=issuer_change_sats,
                             auxiliary_input_sats=auxiliary_input_sats, auxiliary_output_sats=auxiliary_output_sats)
    if expected_fee_sats is not None and fee != _sats(expected_fee_sats, "expected miner fee"):
        raise ValueError("actual miner fee differs from the approved fee")
    return budget
