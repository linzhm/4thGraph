"""Live-node evidence and policy checks for the managed Demo-70 profile."""

from decimal import Decimal
from hashlib import sha256

from lifecycle import integer, wire
from managed_issuance import DeploymentPrepared
from managed_lifecycle import companion_funding
from proof_lineage import MANAGED_STATE, POLICY_SCHEMA, parse_outpoint, token_state, verify_lineage
from shared.transaction import Output, Transaction
from testnet_rpc import AdoptedTestnetHeaders, verify_probe


def require_policy(policy, *, require_anchor=True):
    if (policy["schema"] != POLICY_SCHEMA or policy.get("state_encoding") != MANAGED_STATE
            or policy.get("network") != "testnet"):
        raise ValueError("expected an explicitly pinned managed Demo-70 testnet policy")
    if require_anchor or "anchor" in policy:
        parse_outpoint(policy["anchor"])


def live_receipt(node, policy, expectation, requests, receipt, spending=None):
    require_policy(policy)
    result = verify_lineage(policy, expectation, requests)
    return {**result, **live_chain_status(node, result, wire(requests[-1]["transaction_hex"]), receipt, spending)}


def live_chain_status(node, verified, raw, receipt, spending=None):
    if wire(receipt["raw"]) != raw:
        raise ValueError("receipt bytes differ from the verified lineage transaction")
    height = integer(receipt["height"], maximum=node.height)
    if height != verified["stages"][-1]["replay_height"]:
        raise ValueError("receipt block height differs from the verified replay height")
    chain = AdoptedTestnetHeaders(node)
    inclusion = verify_probe(receipt, chain[height], height)
    txid, vout = parse_outpoint(verified["outpoint"])
    transaction = Transaction.parse(raw)
    if txid != transaction.txid_wire() or vout >= len(transaction.outputs):
        raise ValueError("live receipt does not contain the exact verified outpoint")
    observed = node.observe(transaction, vout)
    spending_evidence = None
    observation_source = "validating-node-gettxout" if observed == "unspent" else None
    if spending is not None:
        spending_height = integer(spending["height"], minimum=height, maximum=node.height)
        spending_evidence = verify_probe(spending, chain[spending_height], spending_height)
        spender = Transaction.parse(wire(spending["raw"]))
        if ((spending_height, spending_evidence["index"]) <= (height, inclusion["index"])
                or not any(txin.txid == txid and txin.vout == vout for txin in spender.inputs)):
            raise ValueError("spending proof does not consume the exact verified outpoint after its creation")
        if observed == "unspent":
            raise ValueError("node observation conflicts with the included spending transaction")
        observed = "spent"
        observation_source = "included-spending-proof"
    chain.ensure_snapshot()
    return {**node.report(), "receipt_block": inclusion["block_hash"], "included_height": height,
            "inclusion": "verified", "confirmations": len(chain) - height, "current_spend": observed,
            "confirmation": "threshold_met", "replay_height_matches_inclusion": True,
            "observation_source": observation_source, "spending_evidence": spending_evidence,
            "spendable_at_selected_tip": observed == "unspent" and verified.get("kind") == "token" and not verified.get("frozen")}


def node_amount(value):
    if type(value) not in (int, Decimal) or not Decimal(value).is_finite():
        raise ValueError("node returned an invalid satoshi amount")
    satoshis = value * 100_000_000
    if satoshis != int(satoshis):
        raise ValueError("node returned an amount below satoshi precision")
    return integer(int(satoshis))


def read_assembled(policy, artifact):
    if (artifact["network"] != "testnet" or artifact["script"] != "verified"
            or wire(artifact["policy_digest"], 32) != wire(policy["profile_sha256"], 32)):
        raise ValueError("expected an assembled artifact for this managed testnet policy")
    tx = Transaction.parse(wire(artifact["signed_transaction"]))
    if tx.txid() != wire(artifact["txid"], 32).hex():
        raise ValueError("assembled transaction does not match the artifact txid")
    return tx


def signed_transaction(policy, artifact):
    require_policy(policy)
    tx = read_assembled(policy, artifact)
    if (len(tx.inputs) != 2 or not 1 <= len(tx.outputs) <= 2 or tx.inputs[1].vout != 0
            or tx.inputs[0].outpoint() == tx.inputs[1].outpoint()):
        raise ValueError("expected distinct token and verifier inputs in the managed layout")
    return tx


def deployment_transaction(policy, artifact):
    deployment = artifact["deployment"]
    action, intent = deployment["action"], deployment["intent"]
    if action not in ("fund", "issue"):
        raise ValueError("expected native deployment funding or issuance")
    funds_anchor = action == "fund" and intent["destination"] == "anchor"
    require_policy(policy, require_anchor=not funds_anchor)
    tx = read_assembled(policy, artifact)
    plan = DeploymentPrepared.build(policy, action, intent)
    if len(tx.inputs) != 1 or not tx.inputs[0].script or tx.with_script(0, b"") != plan.transaction:
        raise ValueError("assembled deployment differs from its approved inputs or outputs")
    if funds_anchor and "anchor" in policy and parse_outpoint(policy["anchor"]) != (tx.txid_wire(), 0):
        raise ValueError("assembled funding does not create the pinned anchor outpoint")
    return tx, plan.parent.outputs[tx.inputs[0].vout]


def observed_inputs(node, tx):
    outputs = []
    for item in tx.inputs:
        row = node.rpc("gettxout", item.txid[::-1].hex(), item.vout, True)
        if not row:
            return None
        if wire(row["bestblock"], 32).hex() != node.tip:
            raise ValueError("funding observation differs from the sampled testnet tip")
        outputs.append(Output(node_amount(row["value"]), wire(row["scriptPubKey"]["hex"])))
    return outputs


def funding_inputs(node, policy, tx):
    outputs = observed_inputs(node, tx)
    if outputs is None:
        return None
    token, verifier = outputs
    token_state(token, wire(policy["token_code_sha256"], 32), managed=True)
    _, verifier_sats = companion_funding(policy)
    if verifier.value != verifier_sats or sha256(verifier.script).digest() != wire(policy["verifier_lock_sha256"], 32):
        raise ValueError("funding observation does not match the pinned verifier Script and value")
    return outputs


def submit_managed(node, policy, artifact, *, check_only=False):
    if "deployment" in artifact:
        tx, expected_input = deployment_transaction(policy, artifact)
        inputs = observed_inputs(node, tx)
        if inputs is not None and inputs != [expected_input]:
            raise ValueError("observed deployment input differs from the exact approved parent output")
    else:
        tx = signed_transaction(policy, artifact)
        inputs = funding_inputs(node, policy, tx)
    raw = tx.serialize()
    signed_hex = raw.hex()
    txid = tx.txid()
    result = {**node.report(), "txid": txid, "inclusion": "unchecked", "current_spend": "unknown"}
    if "deployment" in artifact:
        result.update(deployment_action=artifact["deployment"]["action"], output_outpoint=f"{txid}:0")
    if inputs is None:
        try:
            known = wire(node.rpc("getrawtransaction", txid, False))
        except ValueError:
            known = b""
        if known != raw:
            raise ValueError("a required managed testnet input is unavailable")
        node.ensure_tip()
        return {**result, "submission": "already-known", "node_script": "unchecked"}

    fee = sum(output.value for output in inputs) - sum(output.value for output in tx.outputs)
    if fee < 0:
        raise ValueError("managed transaction spends more satoshis than its observed funding")
    relay = node.network_info.get("relayfee")
    minimum = node.rpc("getmempoolinfo").get("mempoolminfee")
    limits = {"relay_satoshis_per_kb": node_amount(relay) if relay is not None else None,
              "mempool_min_satoshis_per_kb": node_amount(minimum) if minimum is not None else None}
    available_floors = [rate for rate in limits.values() if rate is not None]
    floor_fee = (max(available_floors) * len(raw) + 999) // 1_000 if available_floors else None
    result.update(fee_satoshis=fee, transaction_bytes=len(raw), observed_fee_policy=limits,
                  fee_satoshis_at_observed_floor=floor_fee,
                  meets_observed_fee_floor=(fee >= floor_fee) if floor_fee is not None else None)
    node.ensure_tip()
    if not check_only:
        if node.rpc("sendrawtransaction", signed_hex) != txid:
            raise ValueError("the testnet node returned a different submitted transaction ID")
        return {**result, "submission": "accepted-by-node"}

    # Let the node select flags and obtain the actual spent outputs at this tip.
    checks = [{"tx": signed_hex, "n": i, "reportflags": True, "prevblockhash": node.tip} for i in range(len(inputs))]
    scripts = node.rpc("verifyscript", checks, False, 5000)
    names = [row["result"] for row in scripts]
    if len(names) != len(inputs) or any(name not in ("ok", "error", "timeout", "skipped") for name in names):
        raise ValueError("testnet node returned unexpected input Script results")
    node.ensure_tip()
    if "error" in names:
        status = "rejected"
    elif names == ["ok"] * len(inputs):
        status = "verified"
    else:
        status = "timeout"
    return {**result, "node_script": status, "input_scripts": scripts, "submission": "unchecked"}
