"""Validate complete inputs offline against explicitly supplied parents and heights."""

from fourthgraph.bsv.engine import CONTEXT_PIN, VERIFIER_PIN, VERIFIER_VERSION, chain_metadata
from fourthgraph.bsv.transaction import Transaction

REQUEST_SCHEMA = "4thgraph.spend-request/1"
SCHEMA = "4thgraph.spend-validation/1"

# The pinned binding exposes several Rust error variants as ValueError. Match
# the exact BadData verdicts so context or adapter failures stay engine errors.
_REJECTION_DIAGNOSTICS = {
    "A provided data is not valid `Output total exceeds input`",
    "A provided data is not valid `Total in exceeds max satoshis`",
    "A provided data is not valid `Total out exceeds max satoshis`",
    "A provided data is not valid `P2SH sunsetted`",
    "A provided data is not valid `Unlock script must be push-only`",
}


def _transaction(raw):
    if not isinstance(raw, str):
        raise ValueError("transactions must be hex strings")
    return Transaction.parse(bytes.fromhex(raw))


def _height(name, value):
    if type(value) is not int or not 0 <= value < 2**32:
        raise ValueError(f"{name} must be an unsigned 32-bit height")
    return value


def _context(request):
    fields = {"schema", "transaction_hex", "parents", "utxo_heights", "spend_height", "activation_height"}
    if not isinstance(request, dict) or request.keys() != fields or request["schema"] != REQUEST_SCHEMA:
        raise ValueError(f"expected a {REQUEST_SCHEMA} request")
    spend = _transaction(request["transaction_hex"])
    if not spend.inputs or not spend.outputs:
        raise ValueError("a spend requires both inputs and outputs")
    if not isinstance(request["parents"], list) or not isinstance(request["utxo_heights"], list):
        raise ValueError("parents and utxo_heights must be arrays")
    parents = {}
    for raw in request["parents"]:
        parent = _transaction(raw)
        txid = parent.txid_wire()
        if txid in parents:
            raise ValueError("parents must contain one transaction per txid")
        parents[txid] = parent
    spend_height = _height("spend_height", request["spend_height"])
    activation = _height("activation_height", request["activation_height"])
    heights = tuple(_height("utxo height", height) for height in request["utxo_heights"])
    if len(heights) != len(spend.inputs) or any(height > spend_height for height in heights):
        raise ValueError("supply a creation height at or before spend_height for each input")
    used, outpoints = {}, set()
    for index, (input_, height) in enumerate(zip(spend.inputs, heights, strict=True)):
        parent = parents.get(input_.txid)
        if parent is None or input_.vout >= len(parent.outputs):
            raise ValueError(f"input {index} has no matching parent output")
        if input_.outpoint() in outpoints:
            raise ValueError(f"duplicate outpoint at input {index}")
        outpoints.add(input_.outpoint())
        if used.setdefault(input_.txid, height) != height:
            raise ValueError(f"input {index} has an inconsistent parent creation height")
    if used.keys() != parents.keys():
        raise ValueError("parents include a transaction unused by this spend")
    return spend, tuple(parents.values()), {"spend_height": spend_height, "activation_height": activation,
                                           "utxo_heights": heights}


def validate_spend(request, *, verifier_fixture=False):
    receipt = {"schema": SCHEMA, "scope": "input-scripts-at-supplied-heights"}
    try:
        spend, parents, context = _context(request)
    except ValueError as error:
        return {**receipt, "status": "request_error", "diagnostic": str(error)}
    receipt.update(txid=spend.txid(), parent_txids=sorted(parent.txid() for parent in parents), **context)
    try:
        engine = chain_metadata()
        receipt["engine"] = {"name": "chain-gang", **engine}
        if verifier_fixture:
            if engine["commit"] != VERIFIER_PIN or engine["version"] != VERIFIER_VERSION:
                raise ValueError(f"verifier replay requires chain-gang {VERIFIER_VERSION} at {VERIFIER_PIN}")
        elif engine["commit"] != CONTEXT_PIN:
            raise ValueError(f"offline verification requires chain-gang {CONTEXT_PIN}")
        from fourthgraph.bsv.chain_gang import validate_at_heights
    except Exception as error:
        return {**receipt, "status": "engine_error", "diagnostic": str(error)}
    try:
        validate_at_heights(spend, parents, **context)
    except Exception as error:
        reason = str(error)
        rejected = isinstance(error, ValueError) and (
            reason.startswith("Error evaluating the script `") or reason in _REJECTION_DIAGNOSTICS
        )
        return {**receipt, "status": "rejected" if rejected else "engine_error", "diagnostic": reason}
    return {**receipt, "status": "accepted"}
