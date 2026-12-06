"""Host-side handoff to a locally selected detached-proof verifier.

The caller supplies transaction facts from an independent replay or parse.
Receipt fields are untrusted and cannot pick the verifier or verification key.
No Script, chain observation, verification-key discovery, or proving happens here.
"""

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

from fourthgraph.bsv.transaction import Outpoint, Output, Transaction


@dataclass(frozen=True)
class Receipt:
    profile_id: str
    parents: tuple[tuple[int, Outpoint], ...]
    output: Outpoint
    proof: bytes
    opening: bytes


@dataclass(frozen=True)
class Claim:
    """Only independently supplied facts reach the verifier as public claims."""

    parents: tuple[tuple[int, Outpoint], ...]
    output: Outpoint
    actual_output: Output


@dataclass(frozen=True)
class RecipientPolicy:
    profile_id: str
    verifier_build: str
    verification_key_sha256: str
    parent_vins: tuple[int, ...]
    output: Outpoint
    max_proof_bytes: int
    max_opening_bytes: int
    verifier_scope: Literal["proof", "fixture"]
    verify: Callable[[Claim, bytes, bytes], bool] | None


@dataclass(frozen=True)
class Report:
    invocation_id: str
    profile_id: str
    verifier_build: str
    verification_key_sha256: str
    output: Outpoint
    verifier_scope: Literal["proof", "fixture"]
    proof_sha256: str | None
    proof_status: Literal["verified", "rejected", "unavailable"]
    reason: str
    renewal: Literal["not_run"] = "not_run"
    script_execution: Literal["not_run"] = "not_run"
    chain_observation: Literal["not_run"] = "not_run"


def verify_handoff(
    invocation_id: str,
    policy: RecipientPolicy,
    receipt: Receipt | None,
    *,
    transaction: Transaction,
) -> Report:
    """Check slots, then give the receipt once to the installed verifier.

    The verifier must bind the full Claim, including the ordered parents and
    exact recipient output, to the proof under its locally trusted key. The
    build/key identifiers describe that installed verifier; they are not a
    substitute for authenticating its installation. A fixture backend can
    exercise the handoff, but its verdict is not proof evidence.
    """
    digest = None

    def report(status, reason):
        return Report(invocation_id, policy.profile_id, policy.verifier_build,
                      policy.verification_key_sha256, policy.output, policy.verifier_scope,
                      digest, status, reason)

    if receipt is None:
        return report("rejected", "missing_receipt")
    if receipt.profile_id != policy.profile_id:
        return report("rejected", "profile_mismatch")
    if (receipt.output != policy.output or policy.output.txid != transaction.txid_wire()
            or not 0 <= policy.output.vout < len(transaction.outputs)):
        return report("rejected", "output_mismatch")
    vins = policy.parent_vins
    if (not vins or len(set(vins)) != len(vins)
            or any(type(vin) is not int or not 0 <= vin < len(transaction.inputs) for vin in vins)):
        raise ValueError("invalid local parent slots")
    parents = tuple((vin, Outpoint(transaction.inputs[vin].txid, transaction.inputs[vin].vout))
                    for vin in vins)
    if len(set(parent for _, parent in parents)) != len(parents):
        return report("rejected", "duplicate_parent")
    if receipt.parents != parents:
        return report("rejected", "parent_mismatch")
    if type(receipt.proof) is not bytes or not 0 < len(receipt.proof) <= policy.max_proof_bytes:
        return report("rejected", "proof_size")
    if type(receipt.opening) is not bytes or not 0 < len(receipt.opening) <= policy.max_opening_bytes:
        return report("rejected", "opening_size")
    digest = sha256(receipt.proof).hexdigest()
    if policy.verify is None:
        return report("unavailable", "verifier_unavailable")
    claim = Claim(parents, policy.output, transaction.outputs[policy.output.vout])
    try:
        verdict = policy.verify(claim, receipt.proof, receipt.opening)
    except Exception:
        # Engine failure cannot stand in for a negative proof verdict.
        return report("unavailable", "verifier_error")
    if policy.verifier_scope == "fixture":
        if verdict is True:
            return report("unavailable", "fixture_accepted")
        if verdict is False:
            return report("unavailable", "fixture_refused")
    elif policy.verifier_scope != "proof":
        return report("unavailable", "invalid_verifier_scope")
    if verdict is True:
        return report("verified", "verifier_accepted")
    if verdict is False:
        return report("rejected", "verifier_rejected")
    return report("unavailable", "invalid_verifier_result")
