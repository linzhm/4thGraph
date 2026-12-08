"""Build and structurally replay BSV transactions with pinned 4thGraph code."""

from argparse import ArgumentParser
from binascii import unhexlify
from dataclasses import replace
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys


FOURTHGRAPH_REVISION = "e3fad76214d1587f69ef56969ec4a8dae5606716"
SCHEMA = "yns.fourthgraph-wire/1"
FINAL_SEQUENCE = 0xFFFFFFFF


def _backend(checkout, names=("transaction", "artifacts")):
    root = Path(checkout).resolve(strict=True)
    commit = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD"], text=True
    ).strip()
    if commit != FOURTHGRAPH_REVISION:
        raise ValueError(f"4thGraph must be checked out at {FOURTHGRAPH_REVISION}")
    changes = subprocess.check_output(
        ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all",
         "--", "src/fourthgraph"],
        text=True,
    )
    if changes:
        raise ValueError("4thGraph source must be clean")
    source = root / "src"
    sys.path.insert(0, str(source))
    try:
        modules = [
            importlib.import_module(f"fourthgraph.bsv.{name}")
            for name in names
        ]
    finally:
        sys.path.pop(0)
    if any(not Path(module.__file__).resolve().is_relative_to(source) for module in modules):
        raise ValueError("the loaded 4thGraph module is outside the approved checkout")
    return modules


def _fields(name, value, required, optional=()):
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    if not set(required) <= value.keys() or value.keys() - set(required) - set(optional):
        raise ValueError(f"{name} has missing or unknown fields")
    return value


def _integer(name, value, maximum):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError(f"{name} must be an integer in 0..{maximum}")
    return value


def _hex(name, value):
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a hexadecimal string")
    try:
        return unhexlify(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a hexadecimal string") from exc


def _prepare(spec, checkout):
    tx_api, script_artifacts = _backend(checkout)
    _fields("transaction intent", spec, ("inputs", "outputs"), ("version", "locktime", "change"))
    version = _integer("version", spec.get("version", 2), 2)
    if version == 0:
        raise ValueError("version must be 1 or 2")
    locktime = _integer("locktime", spec.get("locktime", 0), FINAL_SEQUENCE)
    if not isinstance(spec["inputs"], list) or not spec["inputs"]:
        raise ValueError("inputs must be a nonempty array")
    if not isinstance(spec["outputs"], list) or not spec["outputs"]:
        raise ValueError("outputs must be a nonempty array")

    inputs, previous_outputs, script_codes = [], [], []
    for index, value in enumerate(spec["inputs"]):
        row = _fields(
            f"input {index}", value, ("previous_transaction_hex", "vout"),
            ("sequence", "script_code_offset"),
        )
        parent = tx_api.Transaction.parse(_hex("previous_transaction_hex", row["previous_transaction_hex"]))
        vout = _integer("vout", row["vout"], FINAL_SEQUENCE)
        if vout >= len(parent.outputs):
            raise ValueError(f"input {index} selects a nonexistent previous output")
        previous = parent.outputs[vout]
        sequence = _integer("sequence", row.get("sequence", FINAL_SEQUENCE), FINAL_SEQUENCE)
        offset = _integer("script_code_offset", row.get("script_code_offset", 0), len(previous.script))
        separators = {
            item["offset"] + 1 for item in script_artifacts.script_listing(previous.script)
            if item["op"] == "OP_CODESEPARATOR"
        }
        if offset and offset not in separators:
            raise ValueError("script_code_offset must follow a previous-output OP_CODESEPARATOR")
        if separators and "script_code_offset" not in row:
            raise ValueError("an input with OP_CODESEPARATOR requires its selected script_code_offset")
        inputs.append(tx_api.Input(parent.txid_wire(), vout, sequence=sequence))
        previous_outputs.append(previous)
        script_codes.append(previous.script[offset:])

    if len({item.outpoint() for item in inputs}) != len(inputs):
        raise ValueError("duplicate input outpoint")
    if locktime and all(item.sequence == FINAL_SEQUENCE for item in inputs):
        raise ValueError("nonzero locktime requires at least one non-final input")

    outputs = []
    for index, value in enumerate(spec["outputs"]):
        row = _fields(f"output {index}", value, ("satoshis", "script_hex"))
        amount = _integer("output satoshis", row["satoshis"], tx_api.MAX_MONEY)
        outputs.append(tx_api.Output(amount, _hex("output script_hex", row["script_hex"])))

    total_in = sum(item.value for item in previous_outputs)
    total_out = sum(item.value for item in outputs)
    if total_in > tx_api.MAX_MONEY or total_out > total_in:
        raise ValueError("transaction input or output total violates money limits")
    if "change" in spec:
        change = _fields("change", spec["change"], ("script_hex", "fee_satoshis"))
        change_script = _hex("change script_hex", change["script_hex"])
        fee = _integer("fee_satoshis", change["fee_satoshis"], total_in - total_out)
        change_value = total_in - total_out - fee
        if change_value:
            outputs.append(tx_api.Output(change_value, change_script))
    else:
        fee = total_in - total_out

    tx = tx_api.Transaction(tuple(inputs), tuple(outputs), version=version, locktime=locktime)
    signing_requests = []
    sighash = tx_api.SIGHASH_ALL | tx_api.FORKID
    for index, (input_, previous, code) in enumerate(zip(inputs, previous_outputs, script_codes, strict=True)):
        preimage = tx_api.preimage_forkid(tx, index, previous.value, code, sighash)
        signing_requests.append({
            "input_index": index,
            "prevout": f"{input_.txid[::-1].hex()}:{input_.vout}",
            "previous_output_satoshis": previous.value,
            "previous_output_script_hex": previous.script.hex(),
            "script_code_hex": code.hex(),
            "sighash": sighash,
            "digest_hex": tx_api.hash256(preimage).hex(),
        })
    return tx_api, tx, {
        "schema": SCHEMA,
        "fourthgraph_revision": FOURTHGRAPH_REVISION,
        "unsigned_transaction_hex": tx.serialize().hex(),
        "unsigned_txid": tx.txid(),
        "fee_satoshis": fee,
        "signing_requests": signing_requests,
    }


def build(spec, checkout):
    """Construct an unsigned candidate and host-side external signing materials."""
    return _prepare(spec, checkout)[2]


def _assembled_report(report, transaction):
    return {
        **report,
        "transaction_hex": transaction.serialize().hex(),
        "txid": transaction.txid(),
        "scope": "ordered transaction fields and actual prevout binding; scripts unchecked",
    }


def assemble(spec, unlocks, checkout):
    """Apply external unlocking scripts in candidate input order."""
    _, transaction, report = _prepare(spec, checkout)
    if not isinstance(unlocks, list) or len(unlocks) != len(transaction.inputs):
        raise ValueError("supply one unlocking script in input order for each input")
    for index, script in enumerate(unlocks):
        transaction = transaction.with_script(index, _hex(f"unlock {index}", script))
    return _assembled_report(report, transaction)


def replay(spec, transaction_hex, checkout):
    """Verify candidate fields and prevout binding against supplied wire bytes."""
    tx_api, expected, report = _prepare(spec, checkout)
    actual = tx_api.Transaction.parse(_hex("transaction_hex", transaction_hex))
    bare = replace(actual, inputs=tuple(replace(item, script=b"") for item in actual.inputs))
    if bare != expected:
        raise ValueError("assembled transaction changes the authorized candidate fields")
    return _assembled_report(report, actual)


def validate_inputs(spec, transaction_hex, context, checkout):
    """Check complete input scripts offline with the pinned chain-gang evaluator."""
    report = replay(spec, transaction_hex, checkout)
    _fields("Script evaluation context", context, ("utxo_heights", "spend_height", "activation_height"))
    engine = importlib.import_module("fourthgraph.bsv.spend_validation")
    parents = list(dict.fromkeys(item["previous_transaction_hex"].lower() for item in spec["inputs"]))
    result = engine.validate_spend({
        **context,
        "schema": engine.REQUEST_SCHEMA,
        "transaction_hex": report["transaction_hex"],
        "parents": parents,
    })
    return {**report, "input_validation": result}


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", default=os.environ.get("YNS_4THGRAPH_CHECKOUT"))
    parser.add_argument("request", type=Path, help="JSON file containing the transaction intent")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--assemble", type=Path, help="JSON array of unlocking scripts in input order")
    actions.add_argument("--replay", type=Path, help="verify an assembled hexadecimal transaction file")
    parser.add_argument("--context", type=Path, help="with --replay, evaluate input scripts at these heights")
    args = parser.parse_args(argv)
    if not args.fourthgraph:
        parser.error("supply --fourthgraph or YNS_4THGRAPH_CHECKOUT")
    if args.context and not args.replay:
        parser.error("--context requires --replay")
    code = 0
    try:
        spec = json.loads(args.request.read_text(encoding="utf-8"))
        if args.assemble:
            result = assemble(spec, json.loads(args.assemble.read_text(encoding="utf-8")), args.fourthgraph)
        elif args.replay:
            raw = args.replay.read_text(encoding="utf-8").strip()
            if args.context:
                context = json.loads(args.context.read_text(encoding="utf-8"))
                result = validate_inputs(spec, raw, context, args.fourthgraph)
                status = result["input_validation"]["status"]
                code = {"accepted": 0, "rejected": 1}.get(status, 2)
            else:
                result = replay(spec, raw, args.fourthgraph)
        else:
            result = build(spec, args.fourthgraph)
    except (ValueError, OSError, ImportError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f"error: {exc}\n")
    print(json.dumps(result, sort_keys=True, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
