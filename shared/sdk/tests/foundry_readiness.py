"""Validate host observations for receive, preparation and onward payment."""

from dataclasses import dataclass
from typing import Literal


class ReadinessMismatch(ValueError):
    """A recorded run did not satisfy the readiness fixture."""


@dataclass(frozen=True)
class WorkWindow:
    started_ns: int
    ready_ns: int

    def after(self, payment_ns):
        return max(0, self.ready_ns - max(self.started_ns, payment_ns))


@dataclass(frozen=True)
class ReadinessTrace:
    source: Literal["inert", "measured"]
    input_outpoint: str
    prepared_outpoint: str
    spent_outpoint: str
    payment_id: str
    received_receipt_id: str
    used_receipt_id: str
    prior_receipt_regenerations: int
    received_ns: int
    preparation_trigger: Literal["receive", "send"]
    preparation: WorkWindow
    send_requested_ns: int
    payment_fixed_ns: int
    send_ready_ns: int
    settlement_proof: WorkWindow | None
    wallet_provenance: WorkWindow | None


def validate_traces(traces):
    """Check the same input and payment under cold and receipt-triggered preparation."""
    if set(traces) != {"cold", "hot"}:
        raise ReadinessMismatch("expected both cold and hot traces")
    cold, hot = traces["cold"], traces["hot"]
    if (cold.input_outpoint, cold.payment_id, cold.received_receipt_id) != (
        hot.input_outpoint, hot.payment_id, hot.received_receipt_id
    ):
        raise ReadinessMismatch("cold and hot must use the same input, payment and prior receipt")
    if ((cold.settlement_proof is None) != (hot.settlement_proof is None)
            or (cold.wallet_provenance is None) != (hot.wallet_provenance is None)):
        raise ReadinessMismatch("cold and hot must cover the same proof tracks")

    for mode, trace in traces.items():
        if (not trace.input_outpoint or not trace.payment_id or
                trace.input_outpoint != trace.prepared_outpoint or trace.input_outpoint != trace.spent_outpoint):
            raise ReadinessMismatch(f"{mode}: preparation and spend must use the exact received outpoint")
        if (not trace.received_receipt_id or trace.received_receipt_id != trace.used_receipt_id
                or trace.prior_receipt_regenerations != 0):
            raise ReadinessMismatch(f"{mode}: reuse the received receipt without regenerating it")
        prep = trace.preparation
        if not (0 <= trace.received_ns <= trace.send_requested_ns <= trace.payment_fixed_ns <= trace.send_ready_ns
                and trace.received_ns <= prep.started_ns <= prep.ready_ns <= trace.send_ready_ns):
            raise ReadinessMismatch(f"{mode}: invalid receive, preparation, payment or send ordering")
        if mode == "hot":
            if trace.preparation_trigger != "receive" or prep.ready_ns >= trace.send_requested_ns:
                raise ReadinessMismatch("hot: receive must trigger preparation and material must be ready before send is requested")
        elif trace.preparation_trigger != "send" or prep.started_ns < trace.send_requested_ns:
            raise ReadinessMismatch("cold: defer preparation until send is requested")

        if trace.settlement_proof is None and trace.wallet_provenance is None:
            raise ReadinessMismatch(f"{mode}: missing new proof readiness")
        for proof in (trace.settlement_proof, trace.wallet_provenance):
            if proof is not None and not trace.received_ns <= proof.started_ns <= proof.ready_ns:
                raise ReadinessMismatch(f"{mode}: invalid proof work window")
        if trace.settlement_proof is not None and trace.settlement_proof.ready_ns > trace.send_ready_ns:
            raise ReadinessMismatch(f"{mode}: settlement proof is required before send is ready")
        if trace.wallet_provenance is not None and trace.wallet_provenance.ready_ns < trace.payment_fixed_ns:
            raise ReadinessMismatch(f"{mode}: the new wallet proof must bind the fixed payment")


def timing_report(trace):
    """Report per-window wall time and elapsed wait without adding overlapping work."""
    payment = trace.payment_fixed_ns

    def window(work):
        if work is None:
            return None
        return {"started_ns": work.started_ns, "ready_ns": work.ready_ns,
                "wall_after_payment_ns": work.after(payment)}

    return {
        "received_ns": trace.received_ns,
        "preparation": window(trace.preparation),
        "send_requested_ns": trace.send_requested_ns,
        "payment_fixed_ns": payment,
        "send_ready_ns": trace.send_ready_ns,
        "payment_to_send_ready_ns": trace.send_ready_ns - payment,
        "settlement_proof": window(trace.settlement_proof),
        "wallet_provenance": window(trace.wallet_provenance),
    }


@dataclass(frozen=True)
class ReceiptPreparation:
    outpoint: str
    trigger: Literal["receive", "send"]
    queued_ns: int
    started_ns: int
    payment_bound_material: tuple[str, ...]


@dataclass(frozen=True)
class MissingReceiptTrace:
    source: Literal["inert", "measured"]
    received_outpoint: str
    reusable_receipt_id: str | None
    accepted_ns: int
    receive_returned_ns: int
    send_requested_ns: int
    preparations: tuple[ReceiptPreparation, ...]


def validate_missing_receipt(trace):
    """Check that receipt acceptance starts preparation for the current output."""
    if trace.reusable_receipt_id is not None:
        raise ReadinessMismatch("receipt bootstrap requires an output without a reusable receipt")
    if len(trace.preparations) != 1:
        raise ReadinessMismatch("expected exactly one preparation for the accepted output")
    preparation, = trace.preparations
    if not trace.received_outpoint or preparation.outpoint != trace.received_outpoint:
        raise ReadinessMismatch("receipt preparation must target the exact received outpoint")
    if preparation.payment_bound_material:
        raise ReadinessMismatch("receipt preparation cannot use next-payment material")
    if preparation.trigger != "receive" or not (
        0 <= trace.accepted_ns <= preparation.queued_ns <= trace.receive_returned_ns < trace.send_requested_ns
        and preparation.queued_ns <= preparation.started_ns < trace.send_requested_ns
    ):
        raise ReadinessMismatch("receive must queue preparation and work must start before send is requested")
    return preparation
