"""Language-neutral application entry point for locally approved Foundry adapters."""

from collections.abc import Mapping
from dataclasses import fields, is_dataclass
from hashlib import sha256
import json
import re
import sys

from fourthgraph.bsv.transaction import Transaction
from fourthgraph.workflow.project_contract import ContractError
from shared.token_foundry import (
    AcceptedOutput, AdapterPin, Operation, Phase, PrepareReceipt, PreparedTransaction,
    ReuseVerifiedReceipt, UnsupportedCapability,
)


APP_VERSION = "foundry.app/1"
MAX_MESSAGE_BYTES = 8 * 1024 * 1024
MAX_JSON_INTEGER = (1 << 53) - 1


class AppError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _json_value(value):
    if isinstance(value, bytes):
        return value.hex()
    if is_dataclass(value):
        return {field.name: _json_value(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, Mapping):
        if not all(isinstance(key, str) for key in value):
            raise TypeError("JSON object keys must be strings")
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if value is None or isinstance(value, (str, bool)):
        return value
    if type(value) is int and abs(value) <= MAX_JSON_INTEGER:
        return value
    raise TypeError("Foundry values must use JSON-safe integers and decimal strings for unit counts")


def _object(value, name):
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    return value


def _fields(value, required, optional=()):
    item = _object(value, "input")
    if not set(required) <= item.keys() or item.keys() - set(required) - set(optional):
        raise ValueError("missing or unexpected request fields")
    return item


def _hex(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[0-9a-f]{2})+", value):
        raise ValueError("expected nonempty lowercase hex bytes")
    return bytes.fromhex(value)


def _units(value):
    if not isinstance(value, str) or not re.fullmatch(r"0|[1-9][0-9]*", value):
        raise ValueError("units must be a canonical decimal string")
    return int(value)


def _output(input):
    return AcceptedOutput(**_fields(input, ("outpoint", "output_sha256", "profile_sha256")))


def _capabilities(adapter, input):
    _fields(input, ())
    return {
        "pin": adapter.pin,
        "operations": [{"operation": operation, "phase": phase} for operation, phase in adapter.capabilities],
        "prepare_received_output": adapter.can_prepare_received_output,
    }


def _build_lock(adapter, input):
    _fields(input, ("template", "params"))
    _object(input["params"], "params")
    return adapter.dispatch(Operation.BUILD_LOCK, Phase.PREPARE, input)


def _recognize(adapter, input):
    _fields(input, ("transaction", "vout"))
    vout = input["vout"]
    if type(vout) is not int or not 0 <= vout <= 0xFFFFFFFF:
        raise ValueError("vout must be an unsigned 32-bit integer")
    raw = _hex(input["transaction"])
    parent = Transaction.parse(raw)
    if parent.serialize() != raw or vout >= len(parent.outputs):
        raise ValueError("recognition requires an exact transaction and existing output")
    return adapter.dispatch(Operation.RECOGNIZE, Phase.VALIDATE, {"parent": parent, "vout": vout})


def _wire_preparation(result):
    return {**_json_value(result), "candidate_sha256": result.candidate_sha256}


def _positive_units(value):
    if _units(value) == 0:
        raise ValueError("operation requires a positive number of units")


def _recipient(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("recipient must be a nonempty profile-specific reference")


def _intent(adapter, operation, intent):
    common = {"context"}
    if operation is Operation.ISSUE:
        _fields(intent, ("recipient", "units"), common)
        _recipient(intent["recipient"])
        _positive_units(intent["units"])
    else:
        if operation is Operation.TRANSFER:
            _fields(intent, ("inputs", "outputs"), common)
            outputs = intent["outputs"]
            if not isinstance(outputs, list) or not outputs:
                raise ValueError("transfer requires recipient allocations")
            for item in outputs:
                _fields(item, ("recipient", "units"))
                _recipient(item["recipient"])
                _positive_units(item["units"])
        elif operation is Operation.BURN:
            _fields(intent, ("inputs", "units"), common | {"change_recipient"})
            _positive_units(intent["units"])
            if "change_recipient" in intent:
                _recipient(intent["change_recipient"])
        else:
            _fields(intent, ("inputs",), common)
        inputs = intent["inputs"]
        if not isinstance(inputs, list) or not inputs:
            raise ValueError("operation requires exact token inputs")
        points = []
        for ref in inputs:
            output = _output(ref)
            if output.profile_sha256 != adapter.pin.profile_sha256:
                raise AppError("PinMismatch", "token input uses a different approved profile")
            points.append(output.outpoint)
        if len(points) != len(set(points)):
            raise ValueError("duplicate token inputs")
    if "context" in intent:
        _object(intent["context"], "context")
    return intent


def _prepare(adapter, input):
    _fields(input, ("operation", "intent"))
    operation = input["operation"]
    if not isinstance(operation, str) or (operation, Phase.PREPARE) not in adapter.capabilities:
        raise UnsupportedCapability(f"unsupported transaction operation: {operation}")
    operation = Operation(operation)
    if operation is Operation.BUILD_LOCK:
        raise UnsupportedCapability("use build_lock for template construction")
    intent = _intent(adapter, operation, _object(input["intent"], "intent"))
    return _wire_preparation(adapter.prepare_transaction(operation, intent))


def _settlement_effects(result, pin):
    try:
        effects = _fields(result.original.get("effects"), ("consumed_outpoints", "minted_units", "burned_units", "outputs"))
        transaction = Transaction.parse(result.transaction)
        if transaction.serialize() != result.transaction:
            raise ValueError("invalid assembled transaction bytes")
        consumed = effects["consumed_outpoints"]
        actual_inputs = {f"{item.txid[::-1].hex()}:{item.vout}" for item in transaction.inputs}
        if not isinstance(consumed, list) or len(consumed) != len(set(consumed)) or set(consumed) - actual_inputs:
            raise ValueError("consumed token outpoints must be distinct transaction inputs")
        minted, burned = _units(effects["minted_units"]), _units(effects["burned_units"])
        op = result.preparation.operation
        if (minted > 0) != (op is Operation.ISSUE) or (burned > 0) != (op is Operation.BURN):
            raise ValueError("amount effects do not match the selected operation")
        outputs = effects["outputs"]
        if not isinstance(outputs, list):
            raise ValueError("token outputs must be listed")
        points = []
        for item in outputs:
            _fields(item, ("outpoint", "output_sha256", "profile_sha256", "units"))
            ref = _output({key: item[key] for key in ("outpoint", "output_sha256", "profile_sha256")})
            txid, index = ref.outpoint.split(":")
            vout = int(index)
            if (ref.profile_sha256 != pin.profile_sha256 or txid != transaction.txid()
                    or vout >= len(transaction.outputs)
                    or ref.output_sha256 != sha256(transaction.outputs[vout].serialize()).hexdigest()):
                raise ValueError("reported token output does not match the assembled TxOut")
            _positive_units(item["units"])
            points.append(ref.outpoint)
        if len(points) != len(set(points)):
            raise ValueError("duplicate token outputs")
    except (KeyError, TypeError, ValueError) as error:
        raise AppError("InvalidBackendResult", str(error)) from error
    return effects


def _assemble(adapter, input):
    _fields(input, ("prepared", "approvals"))
    prepared = _fields(input["prepared"], ("operation", "pin", "candidate", "candidate_sha256", "original"))
    prepared_pin = AdapterPin(**_fields(
        prepared["pin"], ("protocol", "profile_sha256", "artifact_sha256", "project_abi", "contract_version"),
    ))
    if prepared_pin != adapter.pin:
        raise AppError("PinMismatch", "prepared transaction uses a different approved adapter")
    candidate = _hex(prepared["candidate"])
    if sha256(candidate).hexdigest() != prepared["candidate_sha256"]:
        raise AppError("CandidateMismatch", "candidate differs from the prepared digest")
    plan = PreparedTransaction(Operation(prepared["operation"]), prepared_pin, candidate,
                               _object(prepared["original"], "original"))
    result = adapter.assemble_transaction(plan, _object(input["approvals"], "approvals"))
    return {"preparation": _wire_preparation(result.preparation), "transaction": result.transaction,
            "effects": _settlement_effects(result, adapter.pin), "original": result.original}


def _validate(adapter, input):
    _fields(input, ("operation", "output", "evidence"), ("expected_units",))
    expected = _units(input["expected_units"]) if "expected_units" in input else None
    result = adapter.validate_receipt(input["operation"], _output(input["output"]),
                                      _object(input["evidence"], "evidence"), expected_units=expected)
    if result.units is not None and (type(result.units) is not int or result.units < 0):
        raise AppError("InvalidBackendResult", "receipt units must be a nonnegative integer or unknown")
    return {field.name: getattr(result, field.name) for field in fields(result) if field.name != "units"} | {
        "units": str(result.units) if result.units is not None else None,
    }


def _prepare_received_output(adapter, input):
    _fields(input, ("output",))
    plan = adapter.prepare_received_output(_output(input["output"]))
    if isinstance(plan, ReuseVerifiedReceipt):
        return {"kind": "reuse_verified_receipt", "output": plan.output, "receipt_ref": plan.receipt_ref}
    kind = "prepare_receipt" if isinstance(plan, PrepareReceipt) else "missing_receipt_prerequisite"
    return {"kind": kind, "output": plan.output, "input_refs": plan.input_refs}


_METHODS = {
    "capabilities": _capabilities,
    "build_lock": _build_lock,
    "recognize": _recognize,
    "prepare": _prepare,
    "assemble": _assemble,
    "validate": _validate,
    "prepare_received_output": _prepare_received_output,
}


def _error(code, message):
    return {"version": APP_VERSION, "ok": False, "error": {"code": code, "message": message}}


class FoundryApplication:
    """Expose configured adapters. A request selects a profile by name only."""

    def __init__(self, profiles):
        self._profiles = dict(profiles)

    def call(self, message):
        try:
            _fields(message, ("version", "profile", "method", "input"))
            if message["version"] != APP_VERSION:
                raise AppError("UnsupportedVersion", "unknown Foundry application version")
            if not isinstance(message["profile"], str) or not message["profile"]:
                raise ValueError("profile must be a nonempty string")
            adapter = self._profiles.get(message["profile"])
            if adapter is None:
                raise AppError("AdapterNotProvided", "profile is not configured in this host")
            if not isinstance(message["method"], str):
                raise ValueError("method must be a string")
            method = _METHODS.get(message["method"])
            if method is None:
                raise AppError("UnsupportedMethod", "unknown Foundry application method")
            payload = _json_value(_object(message["input"], "input"))
            result = method(adapter, payload)
        except AppError as error:
            return _error(error.code, str(error))
        except (UnsupportedCapability, ContractError) as error:
            return _error(error.status, str(error))
        except (KeyError, ValueError, TypeError, OverflowError) as error:
            return _error("InvalidRequest", str(error))
        except (OSError, RuntimeError):
            return _error("InfrastructureError", "approved adapter could not complete the request")
        try:
            return {"version": APP_VERSION, "ok": True, "result": _json_value(result)}
        except TypeError:
            return _error("InvalidBackendResult", "approved adapter returned a non-serializable result")


def serve_stdio(host):
    """Serve one bounded local exchange."""
    wire = sys.stdin.buffer.read(MAX_MESSAGE_BYTES + 1)
    try:
        if not wire or len(wire) > MAX_MESSAGE_BYTES:
            raise ValueError("request outside the message limit")
        response = host.call(json.loads(wire))
    except (ValueError, RecursionError):
        response = _error("InvalidRequest", "expected a bounded JSON request")
    encoded = json.dumps(response, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    if len(encoded) > MAX_MESSAGE_BYTES:
        encoded = json.dumps(_error("ResultTooLarge", "response exceeds the message limit")).encode("ascii")
    sys.stdout.buffer.write(encoded + b"\n")
