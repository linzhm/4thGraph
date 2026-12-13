"""Cache policy for YNS answers already verified by the local resolver."""

from dataclasses import dataclass
from time import monotonic


@dataclass(frozen=True)
class View:
    block: str
    height: int


@dataclass(frozen=True)
class Query:
    namespace: str
    rules: str
    name: str
    record_type: str


@dataclass(frozen=True)
class CachePolicy:
    record_ttl: int
    absence_ttl: int
    max_age: int
    stale_for: int = 0
    failure_ttl: int = 3

    def __post_init__(self):
        limits = (self.record_ttl, self.absence_ttl, self.max_age, self.stale_for)
        if any(type(n) is not int or n < 0 for n in limits) or not (
            type(self.failure_ttl) is int and 1 <= self.failure_ttl <= 300
        ):
            raise ValueError("invalid cache durations")


@dataclass(frozen=True)
class CachedAnswer:
    view: View
    outcome: str
    value: str | None
    ttl: int
    verified_at: float
    fresh_until: float
    discard_after: float
    expire_at_height: int | None
    dependencies: frozenset


@dataclass(frozen=True)
class CacheResult:
    status: str
    answer: CachedAnswer | None = None
    remaining_ttl: int = 0


class LookupCache:
    """Apply local timers without elevating cached evidence into a newer view."""

    def __init__(self, policy, *, clock=monotonic):
        self._policy = policy
        self._clock = clock
        self._answers = {}
        self._failures = {}

    def peek(self, key):
        """Return immutable cache metadata; the owner must synchronize access."""
        return self._answers.get(key)

    def store_verified(self, key, view, outcome, value, *, ttl, verified_at,
                       expire_at_height=None, dependencies=(), permanent=False, now=None):
        """Accept only a result already checked against an independent view.

        verified_at uses this resolver's monotonic clock. ttl is the remaining
        lifetime at that instant, after applying any authenticated limit.
        Set permanent only for an authenticated authorization without an expiry.
        """
        now = self._clock() if now is None else now
        if outcome not in ("record", "record_absent", "name_absent"):
            raise ValueError("cache requires an authenticated record or absence")
        if (outcome == "record" and not isinstance(value, str)) or (outcome != "record" and value is not None):
            raise ValueError("cache outcome and value do not match")
        if type(ttl) is not int or ttl < 0 or not 0 <= verified_at <= now:
            raise ValueError("invalid TTL or local verification time")
        if type(permanent) is not bool or (permanent and (outcome == "name_absent" or expire_at_height is not None)):
            raise ValueError("invalid permanent cache authorization")
        if (outcome != "name_absent" and not permanent
                and (type(expire_at_height) is not int or expire_at_height <= view.height)):
            raise ValueError("a lease-dependent answer needs a future expiration height")
        dependencies = frozenset(dependencies)
        if outcome != "name_absent" and not dependencies:
            raise ValueError("a lease-dependent answer needs its authorization outpoints")
        limit = self._policy.record_ttl if outcome == "record" else self._policy.absence_ttl
        lifetime = min(ttl, limit)
        if lifetime == 0:
            self._answers.pop(key, None)
            return
        fresh_until = verified_at + min(lifetime, self._policy.max_age)
        stale_for = self._policy.stale_for if outcome == "record" else 0
        answer = CachedAnswer(
            view, outcome, value, lifetime, verified_at, fresh_until, fresh_until + stale_for,
            expire_at_height, dependencies,
        )
        old = self._answers.get(key)
        if (old is not None and now < old.discard_after and old.view == view
                and old.outcome == outcome and old.value == value and old.verified_at >= verified_at):
            return
        self._answers[key] = answer

    def lookup(self, key, selected, *, in_selected_chain, public_read=False, refresh_failed=False, now=None):
        """Return cached, historical or stale data; sensitive callers must refresh."""
        answer = self._answers.get(key)
        if answer is None:
            return CacheResult("refresh_required")
        now = self._clock() if now is None else now
        if now >= answer.discard_after:
            self._answers.pop(key, None)
            return CacheResult("refresh_required")
        if (answer.view.height > selected.height
                or (answer.view.height == selected.height and answer.view != selected)
                or (answer.view != selected and not in_selected_chain(answer.view, selected))
                or (answer.expire_at_height is not None and selected.height >= answer.expire_at_height)):
            return CacheResult("refresh_required")
        if not public_read:
            return CacheResult("refresh_required")
        if now < answer.fresh_until:
            if answer.view == selected:
                return CacheResult("cached", answer, int(answer.fresh_until - now))
            if answer.outcome == "record":
                return CacheResult("historical", answer)
        elif refresh_failed and answer.outcome == "record":
            return CacheResult("stale", answer)
        return CacheResult("refresh_required")

    def invalidate_outpoint(self, outpoint):
        """Discard all dependent answers after verifying a spend on the selected chain."""
        for key in [key for key, answer in self._answers.items() if outpoint in answer.dependencies]:
            del self._answers[key]

    def discard(self, key):
        """Drop an answer superseded by a different verified authorization."""
        self._answers.pop(key, None)

    def remember_failure(self, key, view, source):
        """Suppress repeated attempts to this source for this exact request and view."""
        now = self._clock()
        self._failures = {item: retry_at for item, retry_at in self._failures.items() if retry_at > now}
        self._failures[(key, view, source)] = now + self._policy.failure_ttl

    def may_retry(self, key, view, source):
        return self._clock() >= self._failures.get((key, view, source), 0)
