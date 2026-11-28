"""Run a registered formula inside a complete synthetic spend."""

from hashlib import sha256
import json
from importlib.metadata import PackageNotFoundError

from fourthgraph.bsv.differential import is_chain_gang_script_rejection
from fourthgraph.bsv.script import asm, number
from fourthgraph.bsv.transaction import Input, Output, Transaction, compact
from .attribution import ranges
from .fixtures import SPEND_FIXTURES
from .formula_fixture import DOT_MAX, MATRIX_MAX
from .validation import CONTEXT_PIN, chain_metadata


CONTEXT = {"spend_height": 4, "activation_height": 10, "utxo_heights": (3,)}
TX_VERSION = 1


def _wrong_square(operands):
    x, = operands
    return ((x + 1) % 11,)


def _wrong_bezier(operands):
    p0, p1, p2, t = operands
    if t in (0, 16):
        # Endpoints are independent of p1, but the tangent changes.
        return p0, p1 - 1 if p1 == 127 else p1 + 1, p2, t
    if max(p0, p1, p2) < 127:
        # A common translation changes the position and preserves the tangent.
        return p0 + 1, p1 + 1, p2 + 1, t
    # Away from t=16, any change to p0 changes the position.
    return p0 - 1 if p0 == 127 else p0 + 1, p1, p2, t


def _wrong_matrix(operands):
    # Change the coefficient of a nonzero row in the right matrix.
    index = 0 if any(operands[4:6]) else 1
    value = operands[index]
    return operands[:index] + (value + (-1 if value == MATRIX_MAX else 1),) + operands[index + 1:]


def _wrong_dot(operands):
    *terms, offset, modulus = operands
    changed = offset + (-1 if offset == DOT_MAX else 1)
    return (*terms, changed, modulus)


FORMULA_WRONG_INPUTS = {"square": _wrong_square, "bezier": _wrong_bezier, "matrix-mul": _wrong_matrix,
                        "modular-dot": _wrong_dot}


def _check_outputs(expected, encode):
    checks = b"".join(encode(item) + asm("OP_EQUALVERIFY") for item in reversed(expected[1:]))
    return checks + encode(expected[0]) + asm("OP_EQUAL")


def spend_profile(fixture):
    if fixture.name not in SPEND_FIXTURES:
        raise ValueError(f"{fixture.name} has no registered spend fixture")
    try:
        engine = chain_metadata()
    except PackageNotFoundError as exc:
        raise ValueError(f"spend evaluation requires pinned chain-gang {CONTEXT_PIN}") from exc
    if engine["commit"] != CONTEXT_PIN:
        raise ValueError(f"spend evaluation requires pinned chain-gang {CONTEXT_PIN}")
    return {"fixture": f"{fixture.name}-output-check/1", "engine": "chain-gang", **engine,
            "context": CONTEXT, "transaction_version": TX_VERSION}


def _verdict(validate, transaction, parent):
    try:
        validate(transaction, (parent,), **CONTEXT)
        return "accepted", None
    except (ValueError, RuntimeError) as exc:
        return ("rejected" if is_chain_gang_script_rejection(exc) else "error"), str(exc)


def linked_spends(fixture, script):
    """Build each oracle-bound parent and its positive and negative spends."""
    wrong_inputs = FORMULA_WRONG_INPUTS.get(fixture.name) or fixture.wrong
    encode = getattr(fixture, "encode", number)
    result_checks = getattr(fixture, "result_checks", None)
    for operands, expected in fixture.vectors():
        depth = asm("OP_DEPTH") + number(len(operands)) + asm("OP_NUMEQUALVERIFY")
        checks = result_checks(expected) if result_checks else _check_outputs(expected, encode)
        lock = depth + script + checks
        parent = Transaction((Input(bytes(32), 0),), (Output(10_000, lock),), version=TX_VERSION)
        witness = b"".join(map(encode, operands))
        spend = Transaction((Input(parent.txid_wire(), 0, witness),),
                            (Output(9_000, asm("OP_1")),), version=TX_VERSION)
        # Replace only the witness with different in-range inputs.
        wrong = wrong_inputs(operands)
        if fixture.name == "square":
            case = {"operand": operands[0], "expected": expected[0], "rejected_operand": wrong[0]}
        else:
            case = {"operands": operands, "expected_outputs": expected, "rejected_operands": wrong}
        rejected_spend = spend.with_script(0, b"".join(map(encode, wrong)))
        yield case, parent, spend, rejected_spend


def spend_attribution(fixture_name, case, parent, spend, script):
    lock = parent.outputs[0].script
    witness = spend.inputs[0].script
    operands = case.get("operands", (case.get("operand"),))
    depth = asm("OP_DEPTH") + number(len(operands)) + asm("OP_NUMEQUALVERIFY")
    if not lock.startswith(depth + script):
        raise ValueError("fixture lock does not match declared component boundaries")
    guard_end = len(depth)
    formula_end = guard_end + len(script)
    parts = [("lock.depth-guard", 0, guard_end), ("lock.formula", guard_end, formula_end),
             ("lock.output-check", formula_end, len(lock))]
    parent_size, spend_size = len(parent.serialize()), len(spend.serialize())
    lock_prefix, witness_prefix = len(compact(len(lock))), len(compact(len(witness)))
    ledger = {"funding.lock": len(lock), "funding.lock_length_prefix": lock_prefix,
              "funding.other_serialized": parent_size-len(lock)-lock_prefix,
              "settlement.witness": len(witness), "settlement.witness_length_prefix": witness_prefix,
              "settlement.other_serialized": spend_size-len(witness)-witness_prefix,
              "funding.total": parent_size, "settlement.total": spend_size,
              "bundle.total": parent_size+spend_size}
    if (sum(ledger[k] for k in ("funding.lock", "funding.lock_length_prefix", "funding.other_serialized")) != parent_size
            or sum(ledger[k] for k in ("settlement.witness", "settlement.witness_length_prefix", "settlement.other_serialized")) != spend_size):
        raise ValueError("transaction ledger does not reconcile")
    identity = sha256(json.dumps({"fixture": fixture_name, "case": case}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"fixture": fixture_name, "case_id": identity, "lock": ranges(lock, parts),
            "witness": {"start": 0, "end": len(witness), "bytes": len(witness), "sha256": sha256(witness).hexdigest()},
            "ledger": ledger, "ledger_scope": "fixture funding plus settlement; other_serialized includes all remaining fields",
            "proof": {"status": "not_measured"}, "complete_spend_stack": {"status": "not_measured"}}


def check_spends(fixture, script, *, attribution=False):
    from fourthgraph.bsv.chain_gang import validate_at_heights

    cases = []
    max_bytes = {}
    for case, parent, spend, rejected_spend in linked_spends(fixture, script):
        for transaction, required in ((spend, "accepted"), (rejected_spend, "rejected")):
            observed, detail = _verdict(validate_at_heights, transaction, parent)
            if observed != required:
                return {"status": "failed", "cases": cases, **case, "txid": transaction.txid(),
                        "expected": required, "observed": observed,
                        "diagnostic": detail or "spend fixture verdict differs from the oracle"}
        parent_bytes = len(parent.serialize())
        spend_bytes = len(spend.serialize())
        sizes = {"lock_script_bytes": len(parent.outputs[0].script), "witness_script_bytes": len(spend.inputs[0].script),
                 "funding_transaction_bytes": parent_bytes, "transaction_bytes": spend_bytes,
                 "path_bytes": parent_bytes + spend_bytes}
        for name, size in sizes.items():
            max_bytes[name] = max(max_bytes.get(name, 0), size)
        measurement = {"attribution": spend_attribution(fixture.name, case, parent, spend, script)} if attribution else {}
        cases.append({**case, **measurement, "lock_sha256": sha256(parent.outputs[0].script).hexdigest(),
                      "parent_txid": parent.txid(), "accepted_txid": spend.txid(),
                      "rejected_txid": rejected_spend.txid(), "bytes": sizes})
    return {"status": "passed", "accepted": len(cases), "rejected": len(cases), "max_bytes": max_bytes, "cases": cases}
