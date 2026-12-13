"""Check compiled Script fragments against shared byte-exact stack vectors."""

from hashlib import sha256
import json
import os

from fourthgraph.benchmark.validation import ACTIVATION_HEIGHT, NODE_FLAGS, SPEND_HEIGHT, UTXO_HEIGHT, Node
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import asm, minimal_push, number, script_operations
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, validate_spend
from fourthgraph.bsv.transaction import Input, Output, Transaction


_TX_VERSION = 1
_NODE_TIMEOUT_MS = 5_000
_RETURN = asm("OP_RETURN")
_DEPTH = asm("OP_DEPTH")
_NUMEQUALVERIFY = asm("OP_NUMEQUALVERIFY")
_EQUALVERIFY = asm("OP_EQUALVERIFY")
_TRUE = asm("OP_1")


def _hex_stack(stack, field):
    if not isinstance(stack, list):
        raise ValueError(f"{field} must be an array of hex strings")
    result = []
    for value in stack:
        if not isinstance(value, str):
            raise ValueError(f"{field} must contain only hex strings")
        try:
            canonical = bytes.fromhex(value).hex()
        except ValueError:
            raise ValueError(f"{field} must contain only complete hex bytes") from None
        if len(canonical) != len(value):
            raise ValueError(f"{field} must contain only complete hex bytes")
        result.append(canonical)
    return result


def validate_script_test_spec(spec):
    """Validate and normalize the public Script vector request."""
    if not isinstance(spec, dict) or spec.keys() - {"vectors", "engines"}:
        raise ValueError("script_test must contain vectors and optional engines")
    vectors = spec.get("vectors")
    if not isinstance(vectors, list) or not vectors:
        raise ValueError("script_test vectors must be a nonempty array")
    engines = spec.get("engines", ["chain_gang"])
    if (not isinstance(engines, list) or "chain_gang" not in engines
            or any(engine not in ("chain_gang", "bsv_node") for engine in engines)
            or len(set(engines)) != len(engines)):
        raise ValueError("script_test engines must include chain_gang and may also include bsv_node")

    fields = {"id", "inputs_hex", "outputs_hex"}
    normalized = []
    ids = set()
    for vector in vectors:
        if not isinstance(vector, dict) or not fields <= vector.keys() <= fields | {"expect"}:
            raise ValueError("each Script vector requires id, inputs_hex and outputs_hex, and optionally expect")
        label = vector["id"]
        if not isinstance(label, str) or not label.strip() or label in ids:
            raise ValueError("Script vector ids must be nonempty and unique")
        expect = vector.get("expect", "accepted")
        if expect not in ("accepted", "rejected"):
            raise ValueError(f"Script vector {label!r} expect must be accepted or rejected")
        normalized.append({
            "id": label,
            "inputs_hex": _hex_stack(vector["inputs_hex"], f"Script vector {label!r} inputs_hex"),
            "outputs_hex": _hex_stack(vector["outputs_hex"], f"Script vector {label!r} outputs_hex"),
            "expect": expect,
        })
        ids.add(label)
    return {"vectors": normalized, "engines": engines.copy()}


def _fixture(script, vector):
    outputs = vector["outputs_hex"]
    checks = [_DEPTH, number(len(outputs)), _NUMEQUALVERIFY]
    checks.extend(minimal_push(bytes.fromhex(value)) + _EQUALVERIFY for value in reversed(outputs))
    lock = script + b"".join(checks) + _TRUE
    unlock = b"".join(minimal_push(bytes.fromhex(value)) for value in vector["inputs_hex"])
    parent = Transaction((Input(bytes(32), 0),), (Output(10_000, lock),), version=_TX_VERSION)
    spend = Transaction((Input(parent.txid_wire(), 0, unlock),), (Output(9_000, _TRUE),), version=_TX_VERSION)
    return spend, parent


def _engines(spec):
    try:
        chain = chain_metadata()
    except (ImportError, ValueError) as error:
        raise ValueError(f"Script vector tests require installed chain-gang {CONTEXT_PIN}") from error
    if chain["commit"] != CONTEXT_PIN:
        raise ValueError(f"Script vector tests require pinned chain-gang {CONTEXT_PIN}")

    node = None
    if "bsv_node" in spec["engines"]:
        cookie = os.environ.get("REGTEST_COOKIE")
        if not cookie:
            raise ValueError("bsv_node Script vector tests require REGTEST_COOKIE or tools/verify_node.sh")
        node = Node(os.environ.get("REGTEST_URL", "http://127.0.0.1:18443"), cookie)
    return chain, node


def _chain_result(spend, parent):
    receipt = validate_spend({
        "schema": REQUEST_SCHEMA,
        "transaction_hex": spend.serialize().hex(),
        "parents": [parent.serialize().hex()],
        "spend_height": SPEND_HEIGHT,
        "activation_height": ACTIVATION_HEIGHT,
        "utxo_heights": [UTXO_HEIGHT],
    })
    result = {"status": receipt["status"]}
    if "diagnostic" in receipt:
        result["diagnostic"] = receipt["diagnostic"]
    if result["status"] == "request_error":
        result["status"] = "engine_error"
    return result


def _node_result(node, spend, parent):
    try:
        # The verifyscript RPC takes milliseconds despite the adapter parameter name.
        (accepted,) = node.verdicts(spend, (parent,), timeout_us=_NODE_TIMEOUT_MS)
    except (OSError, ValueError, TypeError, KeyError) as error:
        return {"status": "engine_error", "diagnostic": str(error)}
    return {"status": "accepted" if accepted else "rejected"}


def compare_scripts(spec, variants):
    """Run the same vectors on the emitted Script of each named variant."""
    for name, script in variants.items():
        # Post-Genesis OP_RETURN can terminate before the appended checker.
        try:
            returns_early = _RETURN in script_operations(script)
        except ValueError as error:
            raise ValueError(f"invalid Script vector variant {name!r}: {error}") from error
        if returns_early:
            raise ValueError(f"Script vector variant {name!r} must not contain OP_RETURN")

    chain, node = _engines(spec)
    vectors = spec["vectors"]
    serialized = json.dumps(vectors, sort_keys=True, separators=(",", ":")).encode()
    context = {
        "scope": "synthetic input with exact main-stack output checks",
        "engines": spec["engines"],
        "vectors_sha256": sha256(serialized).hexdigest(),
        "vector_count": len(vectors),
        "transaction_version": _TX_VERSION,
        "chain_gang": chain,
        "bsv_node_version": node.version if node else None,
        "bsv_node_profile": os.environ.get("SCRIPT_LAB_REGTEST_PROFILE") if node else None,
        "context": {"spend_height": SPEND_HEIGHT, "activation_height": ACTIVATION_HEIGHT,
                    "utxo_height": UTXO_HEIGHT, "node_flags": NODE_FLAGS if node else None,
                    "node_timeout_ms": _NODE_TIMEOUT_MS if node else None},
    }
    observations = {}
    for name, script in variants.items():
        cases = {}
        for vector in vectors:
            spend, parent = _fixture(script, vector)
            results = {"chain_gang": _chain_result(spend, parent)}
            if node:
                results["bsv_node"] = _node_result(node, spend, parent)
            expected = vector["expect"]
            passed = all(result["status"] == expected for result in results.values())
            cases[vector["id"]] = {"expected": expected, "status": "passed" if passed else "failed",
                                   "engines": results}
        passed = all(case["status"] == "passed" for case in cases.values())
        observations[name] = {"status": "passed" if passed else "failed", "cases": cases}
    return context, observations
