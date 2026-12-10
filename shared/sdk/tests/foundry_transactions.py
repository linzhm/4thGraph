"""Synthetic, unsigned transaction shapes for the Foundry Test Kit.

Token units and output commitment labels are fixture metadata. Protocol adapters
must provide and authenticate their own rules and evidence.
"""
from dataclasses import dataclass
from hashlib import sha256
import json

from fourthgraph.bsv.transaction import MAX_MONEY, Input, Output, Transaction
from shared.token_foundry import Operation, Phase, UnsupportedCapability


TOTAL_UNITS = 12_000
TOKEN_SATS = 10_000
FEE_SATS = 500
SPONSOR_SATS = 1_000_000


class FixtureError(ValueError):
    pass


@dataclass(frozen=True)
class Source:
    index: int
    parent: Transaction
    vout: int
    units: int
    output_coverage: str = "all_outputs"


@dataclass(frozen=True)
class Destination:
    index: int
    output: Output
    units: int


@dataclass(frozen=True)
class Contribution:
    participant: str
    sources: tuple[Source, ...] = ()
    destinations: tuple[Destination, ...] = ()


@dataclass(frozen=True)
class Scenario:
    name: str
    operation: Operation
    contributions: tuple[Contribution, ...]
    minted: int = 0
    burned: int = 0


@dataclass(frozen=True)
class FrozenCandidate:
    scenario: Scenario
    transaction: Transaction
    sources: tuple[Source, ...]
    destinations: tuple[Destination, ...]
    fee_sats: int
    sponsor_sats: int


def _split(total, n):
    if not 1 <= n <= total:
        raise FixtureError("invalid number of participants")
    quotient, remainder = divmod(total, n)
    return tuple(quotient + (i < remainder) for i in range(n))


def _placeholder(kind, index):
    # Inert OP_RETURN payloads do not provide a token or a spendable output.
    return b'\x00\x6a\x20' + sha256(f"{kind}:{index}".encode()).digest()


def _parent(index):
    previous = sha256(f"source:{index}".encode()).digest()
    return Transaction((Input(previous, 0),), (Output(TOKEN_SATS, _placeholder('parent', index)),))


def transfer_scenario(inputs, outputs):
    input_amounts = _split(TOTAL_UNITS, inputs)
    output_amounts = _split(TOTAL_UNITS, outputs)
    contributions = []
    for i, units in enumerate(input_amounts):
        contributions.append(Contribution(f"input-{i}", (Source(i, _parent(i), 0, units),)))
    for i, units in enumerate(output_amounts):
        output = Output(TOKEN_SATS, _placeholder('destination', i))
        contributions.append(Contribution(f"output-{i}", destinations=(Destination(i, output, units),)))
    return Scenario(f"transfer-{inputs}-{outputs}", Operation.TRANSFER, tuple(contributions))


def issue_scenario():
    output = Destination(0, Output(TOKEN_SATS, _placeholder('destination', 0)), TOTAL_UNITS)
    return Scenario("issue", Operation.ISSUE, (Contribution("issuer", destinations=(output,)),), minted=TOTAL_UNITS)


def burn_scenario():
    source = Source(0, _parent(0), 0, TOTAL_UNITS)
    return Scenario("burn", Operation.BURN, (Contribution("owner", (source,)),), burned=TOTAL_UNITS)


def _ordered_slots(scenario: Scenario) -> tuple[tuple[Source, ...], tuple[Destination, ...]]:
    """Validate the shared case without consulting transaction bytes or commitments."""
    if scenario.operation not in (Operation.ISSUE, Operation.TRANSFER, Operation.BURN):
        raise FixtureError("expected an issue, transfer or burn scenario")
    names = [part.participant for part in scenario.contributions]
    if any(not isinstance(name, str) or not name for name in names) or len(set(names)) != len(names):
        raise FixtureError("participants must have nonempty, unique names")
    source_slots = tuple(source for part in scenario.contributions for source in part.sources)
    destination_slots = tuple(dest for part in scenario.contributions for dest in part.destinations)
    for slots in (source_slots, destination_slots):
        positions = [slot.index for slot in slots]
        if any(type(index) is not int for index in positions) or set(positions) != set(range(len(slots))):
            raise FixtureError("positions must be unique and contiguous")
        if any(type(slot.units) is not int or slot.units <= 0 for slot in slots):
            raise FixtureError("token units must be positive integers")

    minted, burned = scenario.minted, scenario.burned
    if any(type(units) is not int or units < 0 for units in (minted, burned)):
        raise FixtureError("minted and burned units must be nonnegative integers")
    if sum(slot.units for slot in source_slots) + minted != sum(slot.units for slot in destination_slots) + burned:
        raise FixtureError("token units must balance")
    return (
        tuple(sorted(source_slots, key=lambda slot: slot.index)),
        tuple(sorted(destination_slots, key=lambda slot: slot.index)),
    )


def freeze(scenario: Scenario, *, sponsor_sats: int = SPONSOR_SATS) -> FrozenCandidate:
    """Build an unsigned synthetic candidate using the declared sponsor budget."""
    sources, destinations = _ordered_slots(scenario)
    if any(source.output_coverage != "all_outputs" for source in sources):
        raise FixtureError("missing output commitment in fixture metadata")
    if any(source.vout < 0 or source.vout >= len(source.parent.outputs) for source in sources):
        raise FixtureError("parent output does not exist")
    inputs = tuple(Input(source.parent.txid_wire(), source.vout) for source in sources)
    if len({item.outpoint() for item in inputs}) != len(inputs):
        raise FixtureError("duplicate source outpoint")

    if type(sponsor_sats) is not int or not 0 <= sponsor_sats <= MAX_MONEY:
        raise FixtureError("invalid synthetic sponsor budget")
    source_sats = sum(source.parent.outputs[source.vout].value for source in sources)
    output_sats = sum(dest.output.value for dest in destinations)
    change = sponsor_sats + source_sats - output_sats - FEE_SATS
    if change < 0:
        raise FixtureError("insufficient synthetic sponsor")
    if change > MAX_MONEY:
        raise FixtureError("synthetic change exceeds the amount limit")
    sponsor_tag = b"foundry-sponsor"
    if sponsor_sats != SPONSOR_SATS:
        sponsor_tag += sponsor_sats.to_bytes(8, "little")
    sponsor = Input(sha256(sponsor_tag).digest(), 0)
    outputs = tuple(dest.output for dest in destinations) + (Output(change, _placeholder("change", 0)),)
    candidate = Transaction(inputs + (sponsor,), outputs)
    return FrozenCandidate(scenario, candidate, sources, destinations, FEE_SATS, sponsor_sats)


def prepare_adapter(candidate, adapter, request_for):
    """Call the host's registered prepare handler using a protocol-owned projection."""
    key = (candidate.scenario.operation, Phase.PREPARE)
    if key not in adapter.capabilities:
        raise UnsupportedCapability(f"unsupported token capability: {key[0]}/{key[1]}")
    return adapter.dispatch(*key, request_for(candidate))


@dataclass(frozen=True)
class ParticipantSlots:
    """The abstract token slots contributed by one participant."""

    participant: str
    input_slots: tuple[int, ...]
    output_slots: tuple[int, ...]


@dataclass(frozen=True)
class ProtocolCase:
    """Abstract shape and quantities supplied to a protocol-owned request builder."""

    name: str
    operation: Operation
    input_units: tuple[int, ...]
    output_units: tuple[int, ...]
    minted: int
    burned: int
    participants: tuple[ParticipantSlots, ...]


def run_protocol_case(adapter, scenario, request_for):
    """Dispatch an adapter request built from a shape, retaining the native result.

    The callback supplies the protocol's own transaction and evidence. It receives
    amounts and participant slots with no synthetic parents, scripts or candidate.
    """
    if adapter is None:
        return {"status": "adapter_not_provided"}
    try:
        sources, destinations = _ordered_slots(scenario)
    except FixtureError as error:
        return {"status": "invalid_scenario", "detail": str(error)}

    key = (scenario.operation, Phase.PREPARE)
    try:
        if key not in adapter.capabilities:
            return {"status": "unsupported"}
        participants = tuple(
            ParticipantSlots(
                part.participant,
                tuple(sorted(source.index for source in part.sources)),
                tuple(sorted(dest.index for dest in part.destinations)),
            )
            for part in sorted(scenario.contributions, key=lambda part: part.participant)
        )
        shape = ProtocolCase(
            scenario.name, scenario.operation, tuple(source.units for source in sources),
            tuple(dest.units for dest in destinations), scenario.minted, scenario.burned, participants,
        )
        request = request_for(shape)
    except Exception as error:
        return {"status": "infrastructure_error", "error_type": type(error).__name__, "detail": str(error)}
    try:
        result = adapter.dispatch(*key, request)
    except UnsupportedCapability:
        return {"status": "unsupported"}
    except Exception as error:
        return {"status": "infrastructure_error", "error_type": type(error).__name__, "detail": str(error)}
    return {"status": "result_returned", "result": result}


def measure(candidate):
    tx = candidate.transaction
    raw = tx.serialize()
    if Transaction.parse(raw) != tx:
        raise FixtureError("transaction did not round-trip")
    return {
        "name": candidate.scenario.name,
        "operation": candidate.scenario.operation,
        "token_inputs": len(candidate.sources),
        "token_outputs": len(candidate.destinations),
        "token_input_units": sum(x.units for x in candidate.sources),
        "token_output_units": sum(x.units for x in candidate.destinations),
        "minted_units": candidate.scenario.minted,
        "burned_units": candidate.scenario.burned,
        "fee_sats": candidate.fee_sats,
        "sponsor_sats": candidate.sponsor_sats,
        "unsigned_candidate_bytes": len(raw),
        "input_bytes": sum(len(x.serialize()) for x in tx.inputs),
        "output_bytes": sum(len(x.serialize()) for x in tx.outputs),
        "sha256": sha256(raw).hexdigest(),
        "token_units_source": "synthetic_metadata",
        "output_commitment_source": "synthetic_metadata",
        "adapter_status": "adapter_not_provided",
        "proof_bytes": None,
        "settlement_bytes": None,
        "proof_generation_ns": None,
        "proof_verification_ns": None,
    }


def report():
    scenarios = [transfer_scenario(m, n) for m, n in ((1, 1), (1, 2), (2, 1), (2, 2), (4, 4))]
    rows = [measure(freeze(scenario)) for scenario in (*scenarios, issue_scenario(), burn_scenario())]
    baseline = rows[0]["unsigned_candidate_bytes"]
    for row in rows[:5]:
        row["unsigned_delta_from_1_to_1"] = row["unsigned_candidate_bytes"] - baseline
    return {"cases": rows, "output_commitment_check": "metadata_only", "recursive_acceptance": "adapter_not_provided"}


if __name__ == "__main__":
    print(json.dumps(report(), indent=2))
