"""Foundry registrations for the native Charter Two-Slot template."""

from prepared_lifecycle_wire import STATE_BYTES, State, read_state
from shared.token_foundry import Adapter, AdapterPin, Operation, Phase
from shared.transaction import Output


def two_slot_template_adapter(approved: AdapterPin, loaded: AdapterPin, policy: bytes) -> Adapter:
    """Bind a verifier policy to an adapter the caller has already authenticated."""
    if loaded.protocol != "spv-token" or policy.hex() != loaded.profile_sha256:
        raise ValueError("expected the approved Charter Two-Slot policy")

    def build(request):
        parameters = request.get("parameters")
        if not isinstance(parameters, str) or len(parameters) != 2 * STATE_BYTES:
            return {"status": "InvalidParameters", "detail": "expected the encoded Two-Slot state"}
        try:
            output = State.parse(bytes.fromhex(parameters)).output(policy)
        except ValueError as error:
            return {"status": "InvalidParameters", "detail": str(error)}
        return {"status": "Built", "lock": output.script.hex(), "txout": output.serialize().hex()}

    def recognize(request):
        output = request.get("output")
        if not isinstance(output, Output):
            return {"status": "MissingContext", "detail": "expected the original TxOut"}
        try:
            state = read_state(output, policy)
        except ValueError as error:
            return {"status": "NoMatch", "detail": str(error)}
        return {"status": "Match", "parameters": state.encode().hex()}

    return Adapter(approved, loaded, {
        (Operation.BUILD_LOCK, Phase.PREPARE): build,
        (Operation.RECOGNIZE, Phase.VALIDATE): recognize,
    })
