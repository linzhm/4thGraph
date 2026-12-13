"""Experimental single-host admission for an already verified signed answer.

YnsClient.resolve uses guarded multi-candidate admission and response caching. The host owns the policy, validates
chain authority independently, and supplies candidates only
from its own ``check_signed_lookup`` call; candidate objects are not wire input.
``SignedAnswer`` and ``Authority`` are publicly constructible Python classes;
their types are shape checks, not proof that verification took place. Never pass
an external or deserialized candidate to this API without re-verifying it.
"""

from bsv_offchain_resolution import SignedAnswer
from bsv_offchain_authority import Authority
from yns_online_policy import OnlinePolicyError, ViewBinding
from contextlib import nullcontext


def authority_binding(authority):
    if type(authority) is not Authority:
        raise ValueError("expected an immutable Authority; host verification is separately required")
    context = authority.context
    root = context["namespace_root"]
    return ViewBinding(network=authority.chain, root_txid=root["txid"], root_vout=root["vout"],
                       rules=authority.rules, target=authority.target, height=authority.height)


def admit_one(policy, watermarks, ticket, candidate):
    """Atomically admit one candidate with respect to one host policy object.

    Returns its ordering status; it does not itself publish or cache a result.
    The selected-view owner and this method must use the same policy object.
    Other policy objects and processes are outside the view-lock guarantee.
    The SQLite transaction still serializes the ordering of all watermark writers.
    """
    if type(candidate) is not SignedAnswer:
        raise ValueError("expected an internally verified candidate")
    if authority_binding(candidate.authority) != ticket.binding:
        raise OnlinePolicyError("candidate authority differs from approved view")

    def validate(interval):
        low, high = interval
        if not candidate.not_before <= low <= high < candidate.not_after:
            raise OnlinePolicyError("signed answer is not valid at the final UTC interval")

    def action(recheck):
        def guard():
            validate(recheck())
        return watermarks.observe_guarded(candidate.scope, candidate.sequence, candidate.digest, guard=guard)

    return policy.run_guarded(ticket, action, validate=validate)


def admit_candidates(policy, watermarks, ticket, candidates, *, check_host=None, host_lock=None):
    """Select one internally verified candidate under the approved host view.

    All candidates must come from the same exact authority, query and scope.
    This is a trusted in-process API, not a parser of external candidate objects.
    """
    candidates = tuple(candidates)
    if not candidates or any(type(candidate) is not SignedAnswer for candidate in candidates):
        raise ValueError("expected internally verified candidates")
    first = candidates[0]
    if authority_binding(first.authority) != ticket.binding:
        raise OnlinePolicyError("candidate authority differs from approved view")
    if any((item.authority, item.name, item.kind, item.scope) !=
           (first.authority, first.name, first.kind, first.scope) for item in candidates):
        raise ValueError("candidates do not share the exact authority, query and scope")
    highest = max(item.sequence for item in candidates)
    top = tuple(item for item in candidates if item.sequence == highest)
    # Identical signed snapshots cannot authenticate different root/openings.
    for item in top:
        for other in top:
            if item.digest == other.digest and (item.root, item.value, item.not_before, item.not_after) != (
                    other.root, other.value, other.not_before, other.not_after):
                raise ValueError("same signed snapshot has inconsistent openings")

    def validate(interval):
        if check_host is not None:
            check_host()
        low, high = interval
        if any(not item.not_before <= low <= high < item.not_after for item in top):
            raise OnlinePolicyError("candidate is not valid at the final UTC interval")

    def action(recheck):
        def guard():
            validate(recheck())
        with host_lock if host_lock is not None else nullcontext():
            return watermarks.select_guarded(first.scope, [(item.sequence, item.digest) for item in candidates], guard=guard)

    status, sequence, digest = policy.run_guarded(ticket, action, validate=validate)
    selected = next((item for item in top if item.sequence == sequence and item.digest == digest), None)
    return status, selected
