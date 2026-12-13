"""Local preparation of portable lineage for an already accepted Token output."""

from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from threading import Lock


@dataclass(frozen=True)
class ReceiptTarget:
    wallet: Path
    outpoint: str
    deployment_sha256: str
    output_sha256: str


@dataclass(frozen=True)
class VerifiedPortableReceipt:
    approval_sha256: str
    evidence_json: str


class ReceiptPreparation:
    """Share one host-owned preparation job per output under one local approval.

    A Future represents preparation, not proof verification or spendability.
    The host supplies both the executor and the worker and owns their lifetime.
    """

    def __init__(self, executor, prepare, *, approval_sha256, deployment_sha256):
        self._executor = executor
        self._prepare = prepare
        self._approval_sha256 = approval_sha256
        self.deployment_sha256 = deployment_sha256
        self._lock = Lock()
        self._entries = {}

    def accepted(self, target: ReceiptTarget, portable: VerifiedPortableReceipt | None = None):
        """Record an accepted output after wallet storage commits."""
        if target.deployment_sha256 != self.deployment_sha256:
            return
        if portable is not None:
            if portable.approval_sha256 != self._approval_sha256:
                return
            with self._lock:
                current = self._entries.get(target)
                if isinstance(current, VerifiedPortableReceipt):
                    return
                self._entries[target] = portable
            if current is not None:
                current.cancel()
            return

        with self._lock:
            current = self._entries.get(target)
            if isinstance(current, VerifiedPortableReceipt):
                return
            if current is not None and not (
                    current.cancelled() or (current.done() and current.exception() is not None)):
                return
            try:
                job = self._executor.submit(self._prepare, target)
            except RuntimeError as error:
                # An unavailable worker does not undo an already committed wallet receipt.
                job = Future()
                job.set_exception(error)
            self._entries[target] = job

    def for_output(self, target: ReceiptTarget) -> VerifiedPortableReceipt | Future | None:
        """Look up existing work when needed, without scheduling or waiting."""
        with self._lock:
            return self._entries.get(target)
