"""Host-side Token Foundry adapter contract."""

from dataclasses import dataclass
from hashlib import sha256
from enum import StrEnum
from re import fullmatch
from types import MappingProxyType
from typing import Callable, Iterable, Literal, Mapping, cast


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


class Phase(StrEnum):
    PREPARE = "prepare"
    ASSEMBLE = "assemble"
    VALIDATE = "validate"


TRANSACTION_OPERATIONS = frozenset({
    Operation.ISSUE, Operation.TRANSFER, Operation.BURN,
    Operation.FREEZE, Operation.UNFREEZE, Operation.SEIZE,
})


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
    output_sha256: str | None = None
    units: int | None = None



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


@dataclass(frozen=True)
class PreparedTransaction:
    operation: Operation
    pin: AdapterPin
    candidate: bytes
    original: Payload

    @property
    def candidate_sha256(self) -> str:
        return sha256(self.candidate).hexdigest()


@dataclass(frozen=True)
class AssembledTransaction:
    preparation: PreparedTransaction
    transaction: bytes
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


    def prepare_transaction(self, operation: str, request: Payload) -> PreparedTransaction:
        if operation not in TRANSACTION_OPERATIONS:
            raise UnsupportedCapability(f"unsupported transaction operation: {operation}")
        op = Operation(operation)
        result = self.dispatch(op, Phase.PREPARE, request)
        candidate = result.get("candidate") if isinstance(result, Mapping) else None
        if not isinstance(candidate, bytes) or not candidate:
            raise TypeError("transaction preparation must return nonempty candidate bytes")
        return PreparedTransaction(op, self.pin, candidate, MappingProxyType(dict(result)))

    def assemble_transaction(self, prepared: PreparedTransaction, approvals: Payload) -> AssembledTransaction:
        if not isinstance(prepared, PreparedTransaction):
            raise TypeError("expected a prepared transaction")
        if prepared.pin != self.pin:
            raise ValueError("prepared transaction uses a different adapter pin")
        if prepared.operation not in TRANSACTION_OPERATIONS:
            raise UnsupportedCapability(f"unsupported transaction operation: {prepared.operation}")
        result = self.dispatch(prepared.operation, Phase.ASSEMBLE,
                               {"candidate": prepared.candidate, "approvals": approvals})
        transaction = result.get("transaction") if isinstance(result, Mapping) else None
        if not isinstance(transaction, bytes) or not transaction:
            raise TypeError("transaction assembly must return nonempty transaction bytes")
        if result.get("candidate_sha256") != prepared.candidate_sha256:
            raise ValueError("assembled transaction uses a different candidate")
        return AssembledTransaction(prepared, transaction, MappingProxyType(dict(result)))

    def validate_receipt(self, operation: str, output: AcceptedOutput, evidence: Payload, *,
                         expected_units: int | None = None) -> ReceiptEvidence:
        if operation not in (Operation.RECEIVE, Operation.VERIFY):
            raise UnsupportedCapability(f"unsupported receipt operation: {operation}")
        if not isinstance(output, AcceptedOutput):
            raise TypeError("expected an exact output under the selected profile")
        if output.profile_sha256 != self.pin.profile_sha256:
            raise ValueError("output uses a different profile")
        if expected_units is not None and (type(expected_units) is not int or expected_units < 0):
            raise ValueError("expected units must be a nonnegative integer")
        result = cast(ReceiptEvidence, self.dispatch(
            operation, Phase.VALIDATE, {"output": output, "evidence": evidence},
        ))
        if result.outpoint != output.outpoint or result.output_sha256 != output.output_sha256:
            raise ValueError("receipt does not match the selected output")
        if expected_units is not None and (type(result.units) is not int or result.units != expected_units):
            raise ValueError("receipt does not match the expected units")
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
