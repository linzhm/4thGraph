"""Replay a Demo-70 proof-companion lineage from a recipient-selected issuance anchor."""

from hashlib import sha256

from lifecycle import integer, public_key, wire
from shared.chain_gang import validate_at_heights
from shared.script import OPS, push
from shared.transaction import Transaction


POLICY_SCHEMA = "spv-token.demo70-lineage-policy/1"
REQUEST_SCHEMA = "4thgraph.spend-request/1"
MANAGED_STATE = "owner33-signed-magnitude-units-v1"
ACTIVE_STATE = "owner33-unsigned-units-v1"
BURN_DOMAIN = b"4thGraph/demo70/burn/v1\0"
MAX_UINT32 = (1 << 32) - 1


def parse_outpoint(value):
    if not isinstance(value, str):
        raise ValueError("expected a txid:vout outpoint")
    txid, _, index = value.partition(":")
    if not index.isascii() or not index.isdecimal() or len(index) > 10:
        raise ValueError("expected a txid:vout outpoint")
    return wire(txid, 32)[::-1], integer(int(index), maximum=MAX_UINT32)


def token_state(output, code_hash, *, managed, active_only=False):
    script = output.script
    if (len(script) <= 36 or script[0] != 34 or script[35] != OPS["OP_CODESEPARATOR"]
            or sha256(script[36:]).digest() != code_hash):
        raise ValueError("output does not carry the pinned token Script")
    owner = public_key(script[1:34].hex()).hex()
    if managed:
        return {"owner": owner, "units": integer(script[34] & 0x7f, minimum=1, maximum=70),
                "frozen": bool(script[34] & 0x80)}
    return {"owner": owner, "units": integer(script[34], minimum=1, maximum=70 if active_only else 255)}


def verify_lineage(policy, expectation, requests):
    if policy["schema"] != POLICY_SCHEMA or len(requests) < 3:
        raise ValueError("expected the Demo-70 policy and ordered issuance-right, mint and proof spends")
    anchor = parse_outpoint(policy["anchor"])
    code = wire(policy["token_code_sha256"], 32)
    verifier = wire(policy["verifier_lock_sha256"], 32)
    identity = wire(policy["profile_sha256"], 32)
    encoding = policy.get("state_encoding")
    if encoding not in (None, MANAGED_STATE, ACTIVE_STATE):
        raise ValueError("unsupported Demo-70 token state encoding")
    managed = encoding == MANAGED_STATE
    active_only = encoding == ACTIVE_STATE
    right_count = integer(policy.get("issuance_right_count", 1), minimum=1, maximum=2)
    activation = integer(policy["chronicle_activation_height"], maximum=MAX_UINT32)
    target_txid, target_vout = parse_outpoint(expectation["outpoint"])
    kind = expectation["kind"]
    if kind not in ("token", "burn"):
        raise ValueError("expected an output kind of token or burn")
    expected_units = integer(expectation["units"], minimum=1, maximum=255)
    expected_state = {"units": expected_units}
    if kind == "token":
        expected_state["owner"] = public_key(expectation["owner"]).hex()
        if managed:
            if type(expectation.get("frozen")) is not bool:
                raise ValueError("managed token expectations must pin whether the output is frozen")
            expected_state["frozen"] = expectation["frozen"]
        elif "frozen" in expectation:
            raise ValueError("the pinned token policy does not support a frozen-state expectation")

    prior_raw = None
    prior_height = None
    prior_txid = None
    seen_inputs = set()
    stages = []
    for index, request in enumerate(requests):
        request_activation = integer(request["activation_height"], maximum=MAX_UINT32)
        if request["schema"] != REQUEST_SCHEMA or request_activation != activation:
            raise ValueError("spend request differs from the pinned replay context")
        if not isinstance(request["parents"], list) or not isinstance(request["utxo_heights"], list):
            raise ValueError("parents and creation heights must be arrays")
        spend_height = integer(request["spend_height"], minimum=activation, maximum=MAX_UINT32)
        heights = tuple(integer(h, minimum=activation, maximum=spend_height) for h in request["utxo_heights"])
        raw = wire(request["transaction_hex"])
        spend = Transaction.parse(raw)
        parent_bytes = tuple(wire(p) for p in request["parents"])
        proof_spend = index >= 2
        expected_inputs = 2 if proof_spend else 1
        if len(spend.inputs) != expected_inputs or len(parent_bytes) != expected_inputs or len(heights) != expected_inputs:
            raise ValueError("unexpected number of inputs, parents or creation heights for the lineage stage")
        issuance_outputs = right_count if index == 0 else 1
        if not spend.outputs or not proof_spend and len(spend.outputs) != issuance_outputs:
            raise ValueError("unexpected output count for the lineage stage")

        parents = tuple(Transaction.parse(p) for p in parent_bytes)
        for txin, parent in zip(spend.inputs, parents, strict=True):
            if txin.txid != parent.txid_wire() or txin.vout >= len(parent.outputs):
                raise ValueError("input does not reference its supplied parent output")
            outpoint = (txin.txid, txin.vout)
            if outpoint in seen_inputs:
                raise ValueError("lineage repeats a spent outpoint")
            seen_inputs.add(outpoint)

        token_input = spend.inputs[0]
        if index == 0:
            if (token_input.txid, token_input.vout) != anchor:
                raise ValueError("issuance does not spend the approved anchor")
        elif token_input.txid != prior_txid or parent_bytes[0] != prior_raw or heights[0] != prior_height:
            raise ValueError("lineage does not spend the preceding transaction at its replay height")
        if index == 1:
            if token_state(spend.outputs[0], code, managed=managed, active_only=active_only).get("frozen"):
                raise ValueError("managed tokens must be minted in the active state")
        if proof_spend:
            token_state(parents[0].outputs[token_input.vout], code, managed=managed, active_only=active_only)
            companion = parents[1].outputs[spend.inputs[1].vout]
            if sha256(companion.script).digest() != verifier:
                raise ValueError("proof input does not spend the pinned verifier Script")

        validate_at_heights(spend, parents, spend_height=spend_height, activation_height=activation,
                            utxo_heights=heights)
        prior_raw, prior_height, prior_txid = raw, spend_height, spend.txid_wire()
        stages.append({"txid": prior_txid[::-1].hex(), "script": "verified",
                       "prevouts": [f"{i.txid[::-1].hex()}:{i.vout}" for i in spend.inputs],
                       "replay_height": spend_height,
                       "proof_companion": "verified" if proof_spend else "not_applicable"})

    if prior_txid != target_txid or target_vout >= len(spend.outputs):
        raise ValueError("expected outpoint must select an output of the final spend")
    selected = spend.outputs[target_vout]
    if kind == "token":
        receipt = token_state(selected, code, managed=managed, active_only=active_only)
        if receipt != expected_state:
            raise ValueError("selected token does not match the expected owner, units or frozen state")
    else:
        record = bytes((OPS["OP_0"], OPS["OP_RETURN"])) + push(BURN_DOMAIN + identity + bytes([expected_units]))
        if selected.value != 0 or selected.script != record:
            raise ValueError("selected output does not match the expected burn record")
        receipt = {"units": expected_units}

    verified = {"outpoint": f"{target_txid[::-1].hex()}:{target_vout}", "kind": kind, **receipt,
                "anchor": f"{anchor[0][::-1].hex()}:{anchor[1]}", "profile_sha256": identity.hex(),
                "verifier_lock_sha256": verifier.hex(), "scope": "offline-scripts-at-supplied-heights",
                "script": "verified", "inclusion": "unchecked", "current_spend": "unknown", "stages": stages}
    if right_count > 1:
        verified["issuance_right"] = stages[1]["prevouts"][0]
    return verified
