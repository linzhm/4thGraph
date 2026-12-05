"""Derive mint circuit constants exclusively from the frozen Demo-70 policy."""

from hashlib import sha256
import json

from demo70_context import FIELDS, PROFILE, limbs, public_signals, read
from lifecycle_profile import accounting, digest, fixture_output, require
from fourthgraph.bsv.transaction import Outpoint, Transaction

SIGNATURE_SCRIPT_BYTES = 72
MINT_STAGES = ("mint-a", "mint-b")


def build_mint_policy():
    profile = read(PROFILE)
    policy, coins = profile["policy"], profile["coins"]
    require(tuple(policy["proof"]["public_inputs"]) == FIELDS, "unexpected Demo-70 receipt ABI")
    steps = {step["id"]: step for step in profile["steps"]}
    genesis = steps["genesis"]
    rights = genesis["vout"]
    require(genesis["vin"] == ["genesis-anchor"] and len(rights) == 2,
            "mint slice expects the two Demo-70 issuance rights")
    accounting(policy, coins, genesis)
    tokens = []
    for slot, name in enumerate(MINT_STAGES):
        step = steps[name]
        require(step["action"] == "mint" and step["vin"] == [rights[slot]] and len(step["vout"]) == 1,
                f"{name}: invalid issuance slots")
        accounting(policy, coins, step)
        tokens.extend(step["vout"])

    policy_hash = digest(policy)
    proof = policy["proof"]
    domain = proof["receipt_hash_domain"].encode() + bytes.fromhex(proof["receipt_hash_domain_terminator"])

    def encode(roles):
        return [fixture_output(policy_hash, role, coins[role]).serialize() for role in roles]

    right_outputs, token_outputs = encode(rights), encode(tokens)
    lengths = {len(output) for output in (*right_outputs, *token_outputs)}
    require(len(lengths) == 1, "mint slice requires common canonical output lengths")
    return {
        "policy_sha256": policy_hash,
        "profile_sha256": sha256(PROFILE.read_bytes()).hexdigest(),
        "public_fields": FIELDS,
        "receipt_domain_hex": domain.hex(),
        "right_roles": rights,
        "token_roles": tokens,
        "right_units": [coins[role]["units"] for role in rights],
        "token_units": [coins[role]["units"] for role in tokens],
        "right_outputs": [output.hex() for output in right_outputs],
        "token_outputs": [output.hex() for output in token_outputs],
        "signature_script_bytes": SIGNATURE_SCRIPT_BYTES,
        "output_bytes": lengths.pop(),
    }


def write_mint_include(context, path):
    domain = bytes.fromhex(context["receipt_domain_hex"])
    token_outputs = [bytes.fromhex(value) for value in context["token_outputs"]]
    functions = {
        "signatureScriptBytes": context["signature_script_bytes"],
        "outputBytes": context["output_bytes"],
        "receiptDomainLength": len(domain),
        "receiptDomain": list(domain),
        "mintPolicyLimbs": limbs(bytes.fromhex(context["policy_sha256"])),
        "rightOutputs": [list(bytes.fromhex(value)) for value in context["right_outputs"]],
        "tokenOutputs": [list(output) for output in token_outputs],
        "tokenOutputHashes": [list(sha256(output).digest()) for output in token_outputs],
        "issuanceUnits": context["right_units"],
        "issuedTokenUnits": context["token_units"],
    }
    lines = ["pragma circom 2.2.3;", "// Generated from lifecycle-profile.json and the existing fixture lock encoder."]
    for name, value in functions.items():
        lines.append(f"function {name}() {{ return {json.dumps(value, separators=(',', ':'))}; }}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def mint_instance(replay, stage, context):
    slot = MINT_STAGES.index(stage)
    parent_request = read(replay / "demo-genesis.input.json")
    request = read(replay / f"demo-{stage}.input.json")
    parent = Transaction.parse(bytes.fromhex(parent_request["transaction_hex"]))
    tx = Transaction.parse(bytes.fromhex(request["transaction_hex"]))
    parent_wire = parent.serialize()
    require(request["parents"] == [parent_wire.hex()] and len(tx.inputs) == 1
            and tx.inputs[0].txid == parent.txid_wire() and tx.inputs[0].vout == slot,
            "native replay missed the exact issuance prevout")
    require(len(parent.inputs) == 1 and len(parent.inputs[0].script) == len(tx.inputs[0].script)
            == context["signature_script_bytes"], "native replay is outside the fixed mint encoding")
    require([item.serialize().hex() for item in parent.outputs] == context["right_outputs"]
            and [item.serialize().hex() for item in tx.outputs] == [context["token_outputs"][slot]],
            "native replay differs from the issuance and mint output roles")
    for name, txid in (("genesis", parent.txid()), (stage, tx.txid())):
        receipt = read(replay / f"demo-{name}.json")
        require(receipt["status"] == "accepted" and receipt["txid"] == txid,
                f"{name}: the actual signed transaction has no accepted Script receipt")

    public = public_signals(context["policy_sha256"], bytes.fromhex(context["receipt_domain_hex"]), tx, 0)
    execution = read(replay / "demo-profile.json")
    require(public == execution["main"][stage]["vout"][0]["receipt_public_inputs"],
            "native replay receipt differs from the same four public inputs")
    return {
        "stage": stage,
        "parent_outpoint": Outpoint(parent.txid_wire(), slot).text(),
        "outpoint": Outpoint(tx.txid_wire(), 0).text(),
        "units": context["token_units"][slot],
        "public_signals": public,
        "witness": {**dict(zip(FIELDS, public, strict=True)),
                    "parent": list(parent_wire), "mint": list(tx.serialize())},
    }
