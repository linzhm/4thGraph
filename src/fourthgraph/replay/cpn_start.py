"""Identity of the funding inputs and initial validation context of a CPN replay."""

from hashlib import sha256
import json

from fourthgraph.bsv.transaction import Transaction
from fourthgraph.reporting import cpn_receipt_scope, transaction_from_record
from fourthgraph.workflow.cpn import canonical


def load_starting_fixture(path):
    fixture = json.loads(path.read_bytes())
    if not isinstance(fixture, dict) or type(fixture.get("schema_version")) is not int or fixture["schema_version"] != 1:
        raise ValueError("expected a version 1 starting fixture")
    return fixture


def describe_start(parent, vouts, context, *, scope, build):
    utxos = [{"outpoint": f"{parent.txid()}:{vout}", "satoshis": parent.outputs[vout].value,
              "locking_script_hex": parent.outputs[vout].script.hex(), "role": "deployment-funder"}
             for vout in vouts]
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


def observed_start(receipt):
    """Resolve the actual deployment inputs of a verified receipt in vin order."""
    scope = cpn_receipt_scope(receipt)
    parent = Transaction.parse(bytes.fromhex(receipt["bootstrap"]["raw"]))
    row = receipt["deployment"]
    tx = transaction_from_record(row, node_observed=scope == "regtest")
    if not tx.inputs or any(txin.txid != parent.txid_wire() for txin in tx.inputs):
        raise ValueError("deployment inputs do not resolve to the recorded funding parent")
    return describe_start(parent, [txin.vout for txin in tx.inputs], row["validation_context"],
                          scope=scope, build=receipt["build"])


def fixed_synthetic_parent(fixture, expected_parent, context, build):
    """Load the versioned test fixture with the existing synthetic funding boundary."""
    parent = Transaction.parse(bytes.fromhex(fixture["parent"]["raw"]))
    expected = describe_start(parent, [0], context, scope="synthetic", build=build)
    if parent != expected_parent or canonical(fixture) != canonical(expected):
        raise ValueError("starting fixture does not match the synthetic funding, context and policy")
    return parent
