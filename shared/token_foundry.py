"""Host-side Token Foundry adapter contract."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Callable, Iterable, Literal, Mapping


CONTRACT_VERSION = 1
PROJECT_ABI = "4thgraph.project-contract/1"


class Operation(StrEnum):
    ISSUE = "issue"
    TRANSFER = "transfer"
    RECEIVE = "receive"
    VERIFY = "verify"
    FREEZE = "freeze"
    UNFREEZE = "unfreeze"
    BURN = "burn"
    SEIZE = "seize"


class Phase(StrEnum):
    PREPARE = "prepare"
    ASSEMBLE = "assemble"
    VALIDATE = "validate"


class UnsupportedCapability(ValueError):
    status = "UnsupportedCapability"


@dataclass(frozen=True)
class AdapterPin:
    protocol: str
    profile_sha256: str
    artifact_sha256: str
    project_abi: str = PROJECT_ABI
    contract_version: int = CONTRACT_VERSION


@dataclass(frozen=True)
class Inclusion:
    evidence: str
    confirmations: int | None


@dataclass(frozen=True)
class TipSpend:
    status: Literal["spent", "unspent"]
    tip_hash: str
    source: str
    evidence_id: str


@dataclass(frozen=True)
class ReceiptEvidence:
    """Accepted claims for one exact outpoint. An absent claim is unknown."""

    outpoint: str
    provenance: Literal["script-replay", "proof"] | None = None
    inclusion: Inclusion | None = None
    spend: TipSpend | None = None


Payload = Mapping[str, object]
Handler = Callable[[Payload], Payload | ReceiptEvidence]


class Adapter:
    """Dispatch registered operations after the host has authenticated the artifact."""

    def __init__(self, approved: AdapterPin, loaded: AdapterPin,
                 handlers: Mapping[tuple[Operation, Phase], Handler]):
        if loaded != approved or loaded.project_abi != PROJECT_ABI or loaded.contract_version != CONTRACT_VERSION:
            raise ValueError("adapter must match the locally approved artifact, ABI, and profile")
        self.pin = loaded
        self._handlers: dict[tuple[Operation, Phase], Handler] = {}
        for (operation, phase), handler in handlers.items():
            op, step = Operation(operation), Phase(phase)
            if (op in (Operation.RECEIVE, Operation.VERIFY)) != (step is Phase.VALIDATE):
                raise ValueError(f"{op} does not have a {step} phase")
            self._handlers[op, step] = handler

    @property
    def capabilities(self) -> tuple[tuple[Operation, Phase], ...]:
        return tuple(sorted(self._handlers))

    def dispatch(self, operation: str, phase: str, request: Payload) -> Payload | ReceiptEvidence:
        try:
            key = Operation(operation), Phase(phase)
        except ValueError:
            raise UnsupportedCapability(f"unsupported token operation or phase: {operation}/{phase}") from None
        handler = self._handlers.get(key)
        if handler is None:
            raise UnsupportedCapability(f"unsupported token capability: {operation}/{phase}")
        result = handler(request)
        if key[1] is Phase.VALIDATE and not isinstance(result, ReceiptEvidence):
            raise TypeError("validation handlers must return receipt evidence")
        return result


def ordered_signing_rows(entries: Iterable[tuple[str, bytes, bytes, bytes]]) -> list[dict[str, object]]:
    """Format ordered wallet requests from protocol-selected keys, digests and sighashes."""
    return [
        {"vin": vin, "role": role, "key": key.hex(), "digest": digest.hex(), "sighash": sighash.hex()}
        for vin, (role, key, digest, sighash) in enumerate(entries)
    ]
