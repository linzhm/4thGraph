"""Check archived Script inputs with the selected Testnet node's limits."""

from lifecycle import integer, wire
from shared.transaction import Transaction
from testnet_rpc import MAX_HEIGHT, RpcError, fee_at_floor, node_amount, observed_relay_floors, verify_scripts


SCRIPT_PROBE_SCHEMA = "spv-token.testnet-script-probe/1"
ARCHIVED_SCOPE = "isolated-regtest-node-admission"
SETTINGS_FIELDS = {
    "maxtxsizepolicy": "max_transaction_bytes",
    "maxscriptsizepolicy": "max_script_bytes",
    "maxstackmemoryusagepolicy": "max_stack_memory_bytes",
    "maxstdtxvalidationduration": "standard_validation_timeout_ms",
    "maxnonstdtxvalidationduration": "nonstandard_validation_timeout_ms",
    "maxtxchainvalidationbudget": "chain_validation_budget_ms",
}


def sample_policy(node):
    fees = observed_relay_floors(node)
    try:
        settings = node.rpc("getsettings")
    except RpcError as error:
        if error.code != -32601:
            raise
        settings = None
    raw = settings if settings is not None else {}
    mining = raw.get("minminingtxfee")
    fees["mining_satoshis_per_kb"] = node_amount(mining) if mining is not None else None
    limits = {label: integer(raw[key]) if key in raw else None for key, label in SETTINGS_FIELDS.items()}
    peers = node.network_info.get("connections")
    headers = node.header_height
    return {"settings": "reported" if settings is not None else "unavailable",
            "connected_peers": integer(peers) if peers is not None else None,
            "header_height": integer(headers, maximum=MAX_HEIGHT) if headers is not None else None,
            "fees": fees, "script_limits": limits}


def probe_transaction(row):
    raw = wire(row["signed_transaction"])
    tx = Transaction.parse(raw)
    if tx.txid() != wire(row["txid"], 32).hex() or not tx.inputs:
        raise ValueError("Script probe transaction does not match its recorded txid")
    checks, input_value = [], 0
    outpoints = set()
    for index, (txin, parent_raw, flags) in enumerate(zip(tx.inputs, row["parents"], row["flags"], strict=True)):
        parent = Transaction.parse(wire(parent_raw))
        outpoint = txin.outpoint()
        if parent.txid_wire() != txin.txid or txin.vout >= len(parent.outputs) or outpoint in outpoints:
            raise ValueError("Script probe needs the exact distinct archived parent outpoints")
        output = parent.outputs[txin.vout]
        outpoints.add(outpoint)
        input_value += output.value
        checks.append({"n": index, "tx": raw.hex(), "flags": integer(flags, maximum=(1 << 32) - 1),
                       "reportflags": True, "txo": {"lock": output.script.hex(), "value": output.value}})
    paid = input_value - sum(output.value for output in tx.outputs)
    if paid < 0:
        raise ValueError("Script probe spends more satoshis than its archived parents")
    return len(raw), paid, checks


def check_probe(node, fixture, policy):
    if fixture["schema"] != SCRIPT_PROBE_SCHEMA or fixture["scope"] != ARCHIVED_SCOPE:
        raise ValueError("expected an archived regtest Script probe")
    profile = wire(fixture["profile_sha256"], 32).hex()
    rows = fixture["transactions"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected signed transactions in the Script probe")
    fees = policy["fees"]
    results = []
    for row in rows:
        size, paid, checks = probe_transaction(row)
        status, scripts = verify_scripts(node, checks)
        if any(result.get("flags") != check["flags"] for result, check in zip(scripts, checks, strict=True)
               if result["result"] == "ok" or "flags" in result):
            raise ValueError("node did not use the recorded Script flags")
        relay = fee_at_floor(size, fees["relay_satoshis_per_kb"], fees["mempool_min_satoshis_per_kb"])
        mining = fee_at_floor(size, fees["mining_satoshis_per_kb"])
        results.append({"name": row["name"], "txid": row["txid"], "transaction_bytes": size, "fee_satoshis": paid,
                        "relay_fee_at_sampled_floor": relay, "mining_fee_at_sampled_floor": mining,
                        "meets_sampled_relay_floor": paid >= relay if relay is not None else None,
                        "meets_sampled_mining_floor": paid >= mining if mining is not None else None,
                        "node_script": status, "input_scripts": scripts})
    return {"scope": "archived-inputs-and-recorded-flags", "profile_sha256": profile, "transactions": results,
            "funding": "unchecked", "submission": "unchecked", "mined_inclusion": "unchecked"}
