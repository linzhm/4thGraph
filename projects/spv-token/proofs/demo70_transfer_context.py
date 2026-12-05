"""Frozen transfer roles and signed wire data for the received-coin proof."""

from hashlib import sha256
import json

from demo70_context import FIELDS, PROFILE, limbs, public_signals, read
from lifecycle_profile import accounting, digest, fixture_key, fixture_output, require, sign_fixture_input
from fourthgraph.bsv.transaction import Input, Outpoint, Transaction

SIGNATURE_WIDTHS = (72, 73)


def transfer_policy():
    profile = read(PROFILE)
    policy, coins = profile["policy"], profile["coins"]
    step, = [step for step in profile["steps"] if step["id"] == "transfer"]
    alternate = profile["alternate"]["step"]
    require(step["action"] == "transfer" and step["vin"] == ["r1", "native-fee-transfer"]
            and step["vout"] == ["r2", "r1-change"] and alternate["vin"] == ["r1"],
            "unexpected Demo-70 transfer roles")
    amounts = accounting(policy, coins, step)
    accounting(policy, coins, alternate)
    proof = policy["proof"]
    require(tuple(proof["public_inputs"]) == FIELDS, "unexpected Demo-70 receipt ABI")
    return {
        "policy_sha256": digest(policy), "profile_sha256": sha256(PROFILE.read_bytes()).hexdigest(),
        "profile_id": proof["profile"], "coins": coins, "change": step, "no_change": alternate,
        "domain": proof["receipt_hash_domain"].encode() + bytes.fromhex(proof["receipt_hash_domain_terminator"]),
        "units": [amounts[field] for field in ("input_a", "output_a", "output_b")],
        "signature_widths": SIGNATURE_WIDTHS,
        "prevout_slots": (0, profile["bootstrap_vout"].index("native-fee-transfer")),
    }


def output_for(policy, role):
    return fixture_output(policy["policy_sha256"], role, policy["coins"][role])


def write_transfer_include(policy, path):
    outputs = [output_for(policy, role).serialize() for role in policy["change"]["vout"]]
    require(len(outputs[0]) == len(outputs[1]), "expected common output width")
    constants = {
        "transferSignatureWidths": policy["signature_widths"],
        "transferPrevoutSlots": policy["prevout_slots"],
        "transferOutputWidth": len(outputs[0]),
        "transferDomainLength": len(policy["domain"]),
        "transferReceiptDomain": list(policy["domain"]),
        "transferPolicyLimbs": limbs(bytes.fromhex(policy["policy_sha256"])),
        "transferOutputs": [list(output) for output in outputs],
        "transferSelectedOutputHash": list(sha256(outputs[0]).digest()),
        "transferUnits": policy["units"],
    }
    lines = ["pragma circom 2.2.3;", "// Generated from the frozen Demo-70 policy and locks."]
    for name, value in constants.items():
        lines.append(f"function {name}() {{ return {json.dumps(value, separators=(',', ':'))}; }}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_transaction(hexadecimal):
    wire = bytes.fromhex(hexadecimal)
    tx = Transaction.parse(wire)
    require(tx.serialize() == wire, "non-canonical signed transaction")
    return tx


def prevouts(tx):
    return tuple(Outpoint(txin.txid, txin.vout) for txin in tx.inputs)


def authorize_roles(tx, parents, policy):
    """Resolve the actual ordered input roles and check the entire change output list."""
    step = policy["change"]
    require(len(tx.inputs) == len(parents) == len(step["vin"]), "unexpected transfer input count")
    for point, parent, role, slot in zip(prevouts(tx), parents, step["vin"], policy["prevout_slots"], strict=True):
        require(point == Outpoint(parent.txid_wire(), slot) and slot < len(parent.outputs)
                and parent.outputs[slot] == output_for(policy, role), f"wrong actual prevout for {role}")
    require(tx.outputs == tuple(output_for(policy, role) for role in step["vout"]), "wrong transfer output roles")
    require(tuple(len(item.script) for item in tx.inputs) == SIGNATURE_WIDTHS, "outside the signed proof encoding")


def sign_from_received(saved, fee_source, policy, *, change):
    parent = parse_transaction(saved["transaction_hex"])
    token = Outpoint(parent.txid_wire(), policy["prevout_slots"][0])
    require(saved["outpoint"] == token.text() and parent.outputs[token.vout] == output_for(policy, "r1"),
            "stored R1 receive record does not bind its exact coin")
    step = policy["change"] if change else policy["no_change"]
    parents = ((parent, token.vout), (fee_source, policy["prevout_slots"][1])) if change else ((parent, token.vout),)
    tx = Transaction(tuple(Input(coin.txid_wire(), slot) for coin, slot in parents),
                     tuple(output_for(policy, role) for role in step["vout"]))
    for index, ((coin, slot), role) in enumerate(zip(parents, step["vin"], strict=True)):
        tx = sign_fixture_input(tx, index, coin.outputs[slot], fixture_key(policy["coins"][role]["holder"]))
    if change:
        authorize_roles(tx, (parent, fee_source), policy)
    return tx


def witness(tx, policy):
    public = public_signals(policy["policy_sha256"], policy["domain"], tx, 0)
    return {**dict(zip(FIELDS, public, strict=True)), "payment": list(tx.serialize())}, public
