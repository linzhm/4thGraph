"""Host-controlled lifetime checks for an independently approved chain view.

This module does not choose a chain, authenticate a clock, or verify YNS
evidence. It is a policy primitive: only its owning host may approve views,
provide clock readings, and decide when to re-establish trust after failure.
"""

from dataclasses import dataclass, field
import math
import re
from threading import RLock


_HASH = re.compile(r"[0-9a-f]{64}")


def _finite(value, name):
    try:
        valid = type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError(f"invalid {name}")
    return value


def _hash(value, name):
    if type(value) is not str or _HASH.fullmatch(value) is None:
        raise ValueError(f"invalid {name}")


@dataclass(frozen=True)
class ViewBinding:
    """Host-approved network, root, rules and exact target; not evidence."""
    network: str
    root_txid: str
    root_vout: int
    rules: str
    target: str
    height: int

    def __post_init__(self):
        for name in ("network", "root_txid", "rules", "target"):
            _hash(getattr(self, name), name)
        for name in ("root_vout", "height"):
            value = getattr(self, name)
            if type(value) is not int or not 0 <= value <= 0xffffffff:
                raise ValueError(f"invalid {name}")


@dataclass(frozen=True)
class ViewTicket:
    binding: ViewBinding
    generation: int
    _issuer: object = field(repr=False)


class OnlinePolicyError(ValueError):
    """The host's online-view or time policy cannot presently be met."""


class PostAdmissionUncertain(OnlinePolicyError):
    """A guarded action returned, but the subsequent view/time check failed.

    ``ordering_status`` describes that action's returned status. It may have
    committed durable data and MUST NOT be treated as permission to publish.
    """

    def __init__(self, ordering_status):
        super().__init__("admission finished but the view or time became invalid")
        self.ordering_status = ordering_status


class OnlinePolicy:
    """Bound an approved view and detect incompatible local clock changes.

    ``clock`` supplies a process-local monotonic value; ``utc`` supplies a
    host-trusted conservative (lower, upper) UTC interval. No clock is implied
    to be trustworthy by this class. A fresh instance starts unapproved; never
    persist its monotonic times and assume they survive a restart.

    The owner must serialize publication of a result or external side effect
    with approval changes. A ticket alone cannot atomically gate other stores.
    """

    def __init__(self, *, clock, utc, max_view_age, max_utc_width, clock_slack):
        if not callable(clock) or not callable(utc):
            raise ValueError("host clock callbacks required")
        self.clock, self.utc = clock, utc
        self.max_view_age = _finite(max_view_age, "maximum view age")
        self.max_utc_width = _finite(max_utc_width, "maximum UTC interval")
        self.clock_slack = _finite(clock_slack, "clock slack")
        self._lock = RLock()
        self._generation = 0
        self._issuer = object()
        self._approved = None
        self._approved_at = None
        self._anchor = None
        self._last_tick = None
        self._clock_failed = False
        self._reading_clock = False
        self._admitting = False
        self._admission_failed = False

    def _reject_reentry(self):
        if self._reading_clock:
            self._clock_failed = True
            raise OnlinePolicyError("clock callback re-entered policy")

    def _reject_change_during_admission(self):
        if self._admitting:
            self._admission_failed = True
            raise OnlinePolicyError("view change re-entered admission")

    def _now(self):
        self._reject_reentry()
        if self._clock_failed:
            raise OnlinePolicyError("clock requires host re-establishment")
        self._reading_clock = True
        try:
            before = _finite(self.clock(), "monotonic time")
            interval = self.utc()
            tick = _finite(self.clock(), "monotonic time")
            if (self._clock_failed or tick < before
                    or (self._last_tick is not None and before < self._last_tick)):
                raise ValueError("clock callback re-entered policy or moved backwards")
            if type(interval) not in (tuple, list) or len(interval) != 2:
                raise ValueError("invalid UTC interval")
            low, high = (_finite(value, "UTC bound") for value in interval)
            if low > high:
                raise ValueError("invalid UTC interval")
            high += tick - before
            if low > high or high - low > self.max_utc_width:
                raise ValueError("UTC interval is invalid or too wide")
            if self._anchor is not None:
                old_tick, old_low, old_high = self._anchor
                elapsed = tick - old_tick
                if tick < self._last_tick:
                    raise ValueError("monotonic clock moved backwards")
                if (high + self.clock_slack < old_low + elapsed
                        or low > old_high + elapsed + self.clock_slack):
                    raise ValueError("UTC interval is inconsistent with elapsed time")
            else:
                self._anchor = tick, low, high
            self._last_tick = tick
            return tick, low, high
        except Exception as error:
            self._clock_failed = True
            raise OnlinePolicyError("clock requires host re-establishment") from error
        finally:
            self._reading_clock = False

    def approve(self, binding):
        """Replace the selected view, after independent host verification.

        Re-approval restarts its age. The host is responsible for ensuring it
        did not simply re-approve an obsolete view. Every approval invalidates
        outstanding tickets, including one for the same block.
        """
        if type(binding) is not ViewBinding:
            raise ValueError("expected an approved view binding")
        with self._lock:
            self._reject_reentry()
            self._reject_change_during_admission()
            tick, _, _ = self._now()
            self._generation += 1
            self._approved, self._approved_at = binding, tick

    def revoke(self):
        with self._lock:
            self._reject_reentry()
            self._reject_change_during_admission()
            self._generation += 1
            self._approved = self._approved_at = None
            return self._generation

    def generation(self):
        """Capture an in-process approval generation for conditional approval."""
        with self._lock:
            self._reject_reentry()
            return self._generation

    def ownership_state(self):
        """Return the current generation and whether any view is approved."""
        with self._lock:
            self._reject_reentry()
            return self._generation, self._approved is not None

    def revoke_if_ticket_valid(self, ticket):
        """Revoke only while the original approval remains valid and current."""
        if type(ticket) is not ViewTicket or ticket._issuer is not self._issuer:
            raise ValueError('expected this policy\'s view ticket')
        with self._lock:
            self._reject_reentry()
            self._reject_change_during_admission()
            self._check(ticket.binding, ticket.generation)
            deadline = self._approved_at + self.max_view_age
            self._generation += 1
            self._approved = self._approved_at = None
            return self._generation, deadline

    def revoke_if_generation(self, expected):
        """Revoke if no other host operation changed the view meanwhile."""
        if type(expected) is not int:
            raise ValueError('expected an approval generation')
        with self._lock:
            self._reject_reentry()
            self._reject_change_during_admission()
            if self._generation != expected:
                raise OnlinePolicyError('view changed during revocation')
            self._generation += 1
            self._approved = self._approved_at = None
            return self._generation

    def approve_if_generation(self, binding, expected, *, before_tick=None):
        """Approve only if no other host operation changed the view meanwhile."""
        if type(binding) is not ViewBinding or type(expected) is not int:
            raise ValueError('expected a view binding and generation')
        if before_tick is not None:
            _finite(before_tick, 'previous view deadline')
        with self._lock:
            self._reject_reentry()
            self._reject_change_during_admission()
            if self._generation != expected:
                raise OnlinePolicyError('view changed during approval')
            tick, _, _ = self._now()
            if before_tick is not None and tick >= before_tick:
                raise OnlinePolicyError('previous view expired before approval')
            self._generation += 1
            self._approved, self._approved_at = binding, tick
            return self._generation

    def _check(self, binding, generation=None):
        if self._admission_failed:
            raise OnlinePolicyError("admission requires host re-establishment")
        if (self._approved is None or binding != self._approved
                or (generation is not None and generation != self._generation)):
            raise OnlinePolicyError("view is not currently approved")
        tick, low, high = self._now()
        if tick - self._approved_at >= self.max_view_age:
            raise OnlinePolicyError("approved view is too old")
        return low, high

    def begin(self, binding):
        """Check before cache/network work; return a ticket and UTC bounds."""
        with self._lock:
            self._reject_reentry()
            interval = self._check(binding)
            return ViewTicket(binding, self._generation, self._issuer), interval

    def begin_timed(self, binding):
        """Begin work and retain a conservative monotonic start for its TTL."""
        with self._lock:
            self._reject_reentry()
            interval = self._check(binding)
            return ViewTicket(binding, self._generation, self._issuer), interval, self._last_tick

    def finish(self, ticket):
        """Check the exact approval again before returning a result.

        A successful check alone does not make later cache/database writes
        atomic with approval or elapsed-time changes.
        """
        if type(ticket) is not ViewTicket or ticket._issuer is not self._issuer:
            raise ValueError("expected a view ticket")
        with self._lock:
            self._reject_reentry()
            return self._check(ticket.binding, ticket.generation)

    def finish_timed(self, ticket):
        """Return final UTC, monotonic tick and remaining approved-view age."""
        if type(ticket) is not ViewTicket or ticket._issuer is not self._issuer:
            raise ValueError("expected a view ticket")
        with self._lock:
            self._reject_reentry()
            interval = self._check(ticket.binding, ticket.generation)
            return interval, self._last_tick, self.max_view_age - (self._last_tick - self._approved_at)

    def run_readonly(self, ticket, action, *, finalize=None):
        """Check a nonmutating host action under the view lock.

        ``finalize``, when supplied, is trusted host code. It receives the
        action result and a recheck callback while this policy remains locked.
        It must recheck the view and clock after any potentially slow work and
        check its own host invalidation generation before publishing a result.
        It must not invoke network, untrusted callbacks or SQLite writes.
        """
        if (type(ticket) is not ViewTicket or ticket._issuer is not self._issuer or not callable(action)
                or (finalize is not None and not callable(finalize))):
            raise ValueError("expected this policy's ticket and trusted read action")
        with self._lock:
            self._reject_reentry()
            self._reject_change_during_admission()
            self._check(ticket.binding, ticket.generation)
            self._admitting = True
            try:
                result = action()
                def recheck():
                    interval = self._check(ticket.binding, ticket.generation)
                    return interval, self._last_tick, self.max_view_age - (self._last_tick - self._approved_at)
                interval, tick, remaining = recheck()
                if finalize is not None:
                    return finalize(result, recheck)
                return result, interval, tick, remaining
            finally:
                self._admitting = False

    def run_guarded(self, ticket, action, *, validate):
        """Run trusted admission under the same lock as view approval.

        The action receives a recheck callback and must call it inside its own
        transaction just before commit; exceptions must roll back that store.
        No network I/O belongs inside this critical section. This cannot lock
        a different policy object or a view selector in another process.
        """
        if (type(ticket) is not ViewTicket or ticket._issuer is not self._issuer
                or not callable(action) or not callable(validate)):
            raise ValueError("expected this policy's ticket and trusted admission action")
        with self._lock:
            self._reject_reentry()
            self._reject_change_during_admission()
            self._check(ticket.binding, ticket.generation)
            self._admitting = True
            try:
                status = action(lambda: self._check(ticket.binding, ticket.generation))
                try:
                    validate(self._check(ticket.binding, ticket.generation))
                except Exception as error:
                    raise PostAdmissionUncertain(status) from error
                return status
            finally:
                self._admitting = False
