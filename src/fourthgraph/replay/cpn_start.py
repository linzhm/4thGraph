"""Resolve and compare the starting inputs recorded for a CPN run."""

from hashlib import sha256

from fourthgraph.bsv.transaction import Transaction
from fourthgraph.cli.io import parse_document
from fourthgraph.reporting import cpn_receipt_scope, output_matches, transaction_from_record
from fourthgraph.workflow.cpn import canonical


def _funding_utxos(parent, vouts):
    if not vouts or len(set(vouts)) != len(vouts) or any(not 0 <= vout < len(parent.outputs) for vout in vouts):
        raise ValueError("expected distinct deployment inputs from the recorded funding parent")
    txid = parent.txid()
    return [{"outpoint": f"{txid}:{vout}", "satoshis": parent.outputs[vout].value,
             "locking_script_hex": parent.outputs[vout].script.hex(), "role": "deployment-funder"} for vout in vouts]


def _check_context(context, input_count):
    if (not isinstance(context, dict)
            or context.keys() != {"activation_height", "spend_height", "utxo_heights"}):
        raise ValueError("expected the initial validation context")
    activation, spend, heights = context["activation_height"], context["spend_height"], context["utxo_heights"]
    if (type(activation) is not int or activation < 0 or type(spend) is not int or spend < 1
            or not isinstance(heights, list) or len(heights) != input_count
            or any(type(height) is not int or not 0 <= height < spend for height in heights)):
        raise ValueError("invalid initial validation heights")


def _require_synthetic(document):
    if (not isinstance(document, dict) or type(document.get("schema_version")) is not int
            or document["schema_version"] != 1 or document.get("evidence_scope") != "synthetic"):
        raise ValueError("expected version 1 synthetic CPN data")


def load_starting_fixture(path):
    fixture = parse_document(path.read_bytes())
    _require_synthetic(fixture)
    parent = Transaction.parse(bytes.fromhex(fixture["parent"]["raw"]))
    if fixture["parent"]["txid"] != parent.txid() or fixture["parent"]["raw"] != parent.serialize().hex():
        raise ValueError("starting fixture parent does not match its serialized transaction")
    utxos = fixture["ordered_utxos"]
    vouts = [int(utxo["outpoint"].rsplit(":", 1)[1]) for utxo in utxos]
    if utxos != _funding_utxos(parent, vouts):
        raise ValueError("starting fixture inputs do not match their serialized parent outputs")
    _check_context(fixture["validation_context"], len(vouts))
    if not isinstance(fixture["policy"], dict):
        raise ValueError("expected the fixture's starting policy")
    return fixture


def describe_start(parent, vouts, context, *, scope, build):
    utxos = _funding_utxos(parent, vouts)
    deployed = sum(row["satoshis"] for row in build["deployment_outputs"])
    return {
        "schema_version": 1,
        "evidence_scope": scope,
        "parent": {"txid": parent.txid(), "raw": parent.serialize().hex()},
        "ordered_utxos": utxos,
        "validation_context": context,
        "policy": {
            "current_u32": build["input"]["value"],
            "sighash": build.get("sighash", build.get("sighash_families")),
            "target": build["target"],
            "stage_authorizers": {stage["name"]: stage["authorizer"] for stage in build["stages"]},
            "deployment_fee_satoshis": sum(row["satoshis"] for row in utxos) - deployed,
            "workflow_fee_satoshis": {route: deployed - row["satoshis"] - build["receipt"]["satoshis"]
                                      for route, row in build["terminal_outputs"].items()},
        },
    }


def start_id(start):
    return sha256(canonical(start)).hexdigest()


def observed_start(receipt, *, require_synthetic=True):
    """Project the actual ordered deployment inputs and the stated policy."""
    if require_synthetic:
        _require_synthetic(receipt)
        scope = "synthetic"
    else:
        scope = cpn_receipt_scope(receipt)
    parent = Transaction.parse(bytes.fromhex(receipt["bootstrap"]["raw"]))
    row = receipt["deployment"]
    tx = transaction_from_record(row, node_observed=scope == "regtest")
    if not tx.inputs or any(txin.txid != parent.txid_wire() for txin in tx.inputs):
        raise ValueError("deployment inputs do not resolve to the recorded funding parent")
    vouts = [txin.vout for txin in tx.inputs]
    utxos = _funding_utxos(parent, vouts)
    context = row["validation_context"]
    _check_context(context, len(utxos))
    bootstrap_height = receipt["bootstrap"]["height"]
    if type(bootstrap_height) is not int or any(height != bootstrap_height for height in context["utxo_heights"]):
        raise ValueError("validation heights differ from the recorded funding parent height")
    build = receipt["build"]
    outputs = build["deployment_outputs"]
    if (len(outputs) != len(tx.outputs)
            or not all(output_matches(actual, expected) for actual, expected in zip(tx.outputs, outputs, strict=True))):
        raise ValueError("deployment outputs differ from the stated plan outputs")
    return describe_start(parent, vouts, context, scope=scope, build=build)


def fixed_synthetic_parent(fixture, expected_parent, context, build):
    """Load the versioned test fixture with the existing synthetic funding boundary."""
    parent = Transaction.parse(bytes.fromhex(fixture["parent"]["raw"]))
    expected = describe_start(parent, [0], context, scope="synthetic", build=build)
    if parent != expected_parent or canonical(fixture) != canonical(expected):
        raise ValueError("starting fixture does not match the synthetic funding, context and policy")
    return parent
