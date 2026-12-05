"""Replay Demo-70 spends from a recipient-selected issuance anchor."""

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


def verify_lineage(policy, expectation, requests, *, wallet_checkpoints=None):
    """Verify from the issuance anchor or from checkpoints read from this wallet's database."""
    renewing = wallet_checkpoints is not None
    if policy["schema"] != POLICY_SCHEMA or (len(requests) != 1 if renewing else len(requests) < 3):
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
    merge_verifier = None
    if "merge_verifier_lock_sha256" in policy:
        if right_count != 2 or not active_only:
            raise ValueError("the merge verifier requires an active dual-issuance policy")
        merge_verifier = wire(policy["merge_verifier_lock_sha256"], 32)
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

    replayed = {}
    seen_inputs = set()
    stages = []
    rights = set()
    used_merge_verifier = False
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
        txid = spend.txid_wire()
        if txid in replayed:
            raise ValueError("lineage repeats a transaction")
        parent_bytes = tuple(wire(p) for p in request["parents"])
        input_count = len(spend.inputs)
        max_inputs = 3 if merge_verifier is not None else 2
        if renewing:
            allowed_inputs = 2 <= input_count <= max_inputs
        else:
            allowed_inputs = input_count == 1 if index == 0 else 1 <= input_count <= max_inputs
        if not allowed_inputs or len(parent_bytes) != input_count or len(heights) != input_count:
            raise ValueError("unexpected number of inputs, parents or creation heights for the lineage stage")
        proof_spend = input_count > 1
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

        source_txids = ()
        if renewing:
            for txin, parent, height in zip(spend.inputs[:-1], parents[:-1], heights[:-1], strict=True):
                outpoint = f"{txin.txid[::-1].hex()}:{txin.vout}"
                checkpoint = wallet_checkpoints.get(outpoint)
                if checkpoint is None:
                    raise ValueError(f"missing wallet checkpoint for token input {outpoint}")
                if (checkpoint["stages"][-1]["replay_height"] != height
                        or checkpoint["output_sha256"] != sha256(parent.outputs[txin.vout].serialize()).hexdigest()):
                    raise ValueError(f"direct parent differs from the wallet checkpoint for {outpoint}")
                if "issuance_right" in checkpoint:
                    rights.add(checkpoint["issuance_right"])
                rights.update(checkpoint.get("issuance_rights", ()))
        elif index == 0:
            token_input = spend.inputs[0]
            if (token_input.txid, token_input.vout) != anchor:
                raise ValueError("issuance does not spend the approved anchor")
            rights_txid = txid
        else:
            token_inputs = spend.inputs[:-1] if proof_spend else spend.inputs
            source_txids = tuple(txin.txid for txin in token_inputs)
            for txin, source_raw, source_height in zip(token_inputs, parent_bytes[:len(token_inputs)],
                                                        heights[:len(token_inputs)], strict=True):
                recorded = replayed.get(txin.txid)
                if recorded is None or recorded[:2] != (source_raw, source_height):
                    raise ValueError("lineage does not spend the preceding transaction at its replay height")
                from_rights = txin.txid == rights_txid
                if (proof_spend and from_rights) or (not proof_spend and not from_rights):
                    raise ValueError("issuance rights must be spent by a mint and later inputs must be tokens")
        if index and not proof_spend:
            if token_state(spend.outputs[0], code, managed=managed, active_only=active_only).get("frozen"):
                raise ValueError("managed tokens must be minted in the active state")
            rights.add(f"{rights_txid[::-1].hex()}:{spend.inputs[0].vout}")
        if proof_spend:
            for txin, parent in zip(spend.inputs[:-1], parents[:-1], strict=True):
                token_state(parent.outputs[txin.vout], code, managed=managed, active_only=active_only)
            companion = parents[-1].outputs[spend.inputs[-1].vout]
            merging = input_count == 3
            if sha256(companion.script).digest() != (merge_verifier if merging else verifier):
                raise ValueError("proof input does not spend the pinned verifier Script")
            used_merge_verifier |= merging

        validate_at_heights(spend, parents, spend_height=spend_height, activation_height=activation,
                            utxo_heights=heights)
        replayed[txid] = (raw, spend_height, source_txids)
        stages.append({"txid": txid[::-1].hex(), "script": "verified",
                       "prevouts": [f"{i.txid[::-1].hex()}:{i.vout}" for i in spend.inputs],
                       "replay_height": spend_height,
                       "proof_companion": "verified" if proof_spend else "not_applicable"})

    if txid != target_txid or target_vout >= len(spend.outputs):
        raise ValueError("expected outpoint must select an output of the final spend")
    used = {target_txid}
    for stage, (_, _, sources) in reversed(replayed.items()):
        if stage in used:
            used.update(sources)
    if len(used) != len(replayed):
        raise ValueError("lineage contains a transaction outside the selected output's ancestry")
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
        if len(rights) == 1:
            verified["issuance_right"] = next(iter(rights))
        else:
            verified["issuance_rights"] = sorted(rights)
    if used_merge_verifier:
        verified["merge_verifier_lock_sha256"] = merge_verifier.hex()
    if renewing:
        verified.update(scope="wallet-local-parent-checkpoints", output_sha256=sha256(selected.serialize()).hexdigest(),
                        ancestor_transactions_replayed=0,
                        execution_verifier_lock_sha256=(merge_verifier if used_merge_verifier else verifier).hex())
    return verified
