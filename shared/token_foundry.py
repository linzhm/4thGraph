"""Host-side Token Foundry adapter contract."""

from dataclasses import dataclass
from enum import StrEnum
from re import fullmatch
from types import MappingProxyType
from typing import Callable, Iterable, Literal, Mapping


CONTRACT_VERSION = 1
# Match the current platform project-contract host. CONTRACT_VERSION is the
# separate Foundry dispatch contract, not the guest ABI version.
PROJECT_ABI = "4thgraph.project-contract"


class Operation(StrEnum):
    BUILD_LOCK = "build_lock"
    RECOGNIZE = "recognize"
    ISSUE = "issue"
    TRANSFER = "transfer"
    RECEIVE = "receive"
    VERIFY = "verify"
    FREEZE = "freeze"
    UNFREEZE = "unfreeze"
    BURN = "burn"
    SEIZE = "seize"


_TRANSACTION_OPERATIONS = (
    Operation.ISSUE, Operation.TRANSFER, Operation.FREEZE,
    Operation.UNFREEZE, Operation.BURN, Operation.SEIZE,
)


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



@dataclass(frozen=True)
class AcceptedOutput:
    """An exact wallet-accepted output under a locally selected profile."""

    outpoint: str
    output_sha256: str
    profile_sha256: str

    def __post_init__(self):
        if (not fullmatch(r"[0-9a-f]{64}:(0|[1-9][0-9]{0,9})", self.outpoint)
                or int(self.outpoint.split(":")[1]) > 0xffffffff):
            raise ValueError("expected a canonical display outpoint")
        for digest in (self.output_sha256, self.profile_sha256):
            if not fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError("expected a canonical SHA-256 digest")


@dataclass(frozen=True)
class ReuseVerifiedReceipt:
    output: AcceptedOutput
    receipt_ref: str


@dataclass(frozen=True)
class PrepareReceipt:
    output: AcceptedOutput
    input_refs: tuple[str, ...]


@dataclass(frozen=True)
class MissingReceiptPrerequisite:
    output: AcceptedOutput
    input_refs: tuple[str, ...]


ReceiptPlan = ReuseVerifiedReceipt | PrepareReceipt | MissingReceiptPrerequisite
ReceiptPlanner = Callable[[AcceptedOutput], ReceiptPlan]


Payload = Mapping[str, object]


@dataclass(frozen=True)
class TemplateResult:
    """A template operation with its approved identity and original response."""

    operation: Literal[Operation.BUILD_LOCK, Operation.RECOGNIZE]
    pin: AdapterPin
    status: str
    original: Payload


Handler = Callable[[Payload], Payload | ReceiptEvidence]


class Adapter:
    """Dispatch registered operations after the host has authenticated the artifact."""

    def __init__(self, approved: AdapterPin, loaded: AdapterPin,
                 handlers: Mapping[tuple[Operation, Phase], Handler], *,
                 receipt_planner: ReceiptPlanner | None = None):
        if loaded != approved or loaded.project_abi != PROJECT_ABI or loaded.contract_version != CONTRACT_VERSION:
            raise ValueError("adapter must match the locally approved artifact, ABI, and profile")
        self.pin = loaded
        self._receipt_planner = receipt_planner
        self._handlers: dict[tuple[Operation, Phase], Handler] = {}
        for (operation, phase), handler in handlers.items():
            op, step = Operation(operation), Phase(phase)
            if (op in (Operation.RECOGNIZE, Operation.RECEIVE, Operation.VERIFY)) != (step is Phase.VALIDATE):
                raise ValueError(f"{op} does not have a {step} phase")
            if op is Operation.BUILD_LOCK and step is not Phase.PREPARE:
                raise ValueError(f"{op} does not have a {step} phase")
            self._handlers[op, step] = handler

    @property
    def capabilities(self) -> tuple[tuple[Operation, Phase], ...]:
        return tuple(sorted(self._handlers))

    @property
    def transaction_methods(self) -> tuple[str, ...]:
        """List registered transaction operation IDs once across all phases."""
        return tuple(sorted({op.value for op, _ in self.capabilities if op in _TRANSACTION_OPERATIONS}))

    def dispatch(self, operation: str, phase: str, request: Payload) -> Payload | ReceiptEvidence | TemplateResult:
        try:
            key = Operation(operation), Phase(phase)
        except ValueError:
            raise UnsupportedCapability(f"unsupported token operation or phase: {operation}/{phase}") from None
        handler = self._handlers.get(key)
        if handler is None:
            raise UnsupportedCapability(f"unsupported token capability: {operation}/{phase}")
        result = handler(request)
        if key[0] in (Operation.BUILD_LOCK, Operation.RECOGNIZE):
            if not isinstance(result, Mapping) or not isinstance(result.get("status"), str):
                raise TypeError("template handlers must return a response with a native status")
            return TemplateResult(key[0], self.pin, result["status"], MappingProxyType(dict(result)))
        if key[0] in (Operation.RECEIVE, Operation.VERIFY) and not isinstance(result, ReceiptEvidence):
            raise TypeError("validation handlers must return receipt evidence")
        return result


    @property
    def can_prepare_received_output(self) -> bool:
        return self._receipt_planner is not None

    def prepare_received_output(self, output: AcceptedOutput) -> ReceiptPlan:
        """Describe detached receipt work for this output after wallet acceptance."""
        if self._receipt_planner is None:
            raise UnsupportedCapability("adapter does not plan receipts for accepted outputs")
        if not isinstance(output, AcceptedOutput):
            raise TypeError("expected an accepted output")
        if output.profile_sha256 != self.pin.profile_sha256:
            raise ValueError("accepted output uses a different profile")
        plan = self._receipt_planner(output)
        if not isinstance(plan, (ReuseVerifiedReceipt, PrepareReceipt, MissingReceiptPrerequisite)):
            raise TypeError("receipt planner must return a supported plan")
        if plan.output != output:
            raise ValueError("receipt plan targets a different output")
        refs = (plan.receipt_ref,) if isinstance(plan, ReuseVerifiedReceipt) else plan.input_refs
        if not isinstance(refs, tuple) or not refs or any(not isinstance(ref, str) or not ref.strip() for ref in refs):
            raise ValueError("receipt plan requires explicit local references")
        return plan


def ordered_signing_rows(entries: Iterable[tuple[str, bytes, bytes, bytes]]) -> list[dict[str, object]]:
    """Format ordered wallet requests from protocol-selected keys, digests and sighashes."""
    return [
        {"vin": vin, "role": role, "key": key.hex(), "digest": digest.hex(), "sighash": sighash.hex()}
        for vin, (role, key, digest, sighash) in enumerate(entries)
    ]
