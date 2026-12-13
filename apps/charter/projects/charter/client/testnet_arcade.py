"""Parse saved BSV Testnet Arcade reports and build an inert BRC-30 fixture."""

from hashlib import sha256
import re

from shared.transaction import Input, Output, Transaction, compact


TXID = re.compile(r"[0-9a-f]{64}")
EF_MARKER = bytes.fromhex("0000000000ef")


def extended_transaction(raw, parents):
    """Encode BRC-30 using the exact preceding outputs; retain the standard txid."""
    tx = Transaction.parse(raw)
    if not tx.inputs or not tx.outputs:
        raise ValueError("Arcade requires transaction inputs and outputs")
    previous = [Transaction.parse(parent) for parent in parents]
    by_txid = {parent.txid_wire(): parent for parent in previous}
    inputs = []
    for txin in tx.inputs:
        parent = by_txid.get(txin.txid)
        if parent is None or txin.vout >= len(parent.outputs):
            raise ValueError("missing Arcade source output for a transaction input")
        inputs.append(txin.serialize() + parent.outputs[txin.vout].serialize())
    ef = b"".join((raw[:4], EF_MARKER, compact(len(inputs)), *inputs, compact(len(tx.outputs)),
                   *(output.serialize() for output in tx.outputs), tx.locktime.to_bytes(4, "little")))
    if len(ef) > 32 * (1 << 20):
        raise ValueError("Arcade transaction exceeds the 32 MiB EF limit")
    return tx.txid(), ef


def _snapshot(snapshot):
    if not isinstance(snapshot, dict) or snapshot.get("network") != "testnet":
        raise ValueError("expected a saved BSV Testnet Arcade report")
    code, response = snapshot.get("http_status"), snapshot.get("arcade_response")
    if type(code) is not int or not 100 <= code <= 599 or not isinstance(response, dict):
        raise ValueError("expected an HTTP status and an Arcade response object")
    return code, response


def _observation(code, response, outcome):
    return {"schema": "spv-token.testnet-arcade/1", "network": "testnet", "transport": "offline-snapshot",
            "evidence": "broadcaster-only", "outcome": outcome, "http_status": code, "arcade_response": response}


def policy(snapshot):
    code, response = _snapshot(snapshot)
    if code != 200:
        return _observation(code, response, "unavailable")
    settings = response.get("policy")
    fee = settings.get("miningFee") if isinstance(settings, dict) else None
    if (not isinstance(fee, dict) or type(fee.get("satoshis")) is not int or fee["satoshis"] < 0
            or type(fee.get("bytes")) is not int or fee["bytes"] < 1
            or type(settings.get("standardFormatSupported")) is not bool):
        raise ValueError("invalid Arcade policy response")
    return _observation(code, response, "reported")


def status(txid, snapshot):
    if not isinstance(txid, str) or TXID.fullmatch(txid) is None:
        raise ValueError("expected a lowercase 64-character BSV txid")
    code, response = _snapshot(snapshot)
    if code == 200:
        if response.get("txid") != txid:
            raise ValueError("Arcade response txid does not match the requested transaction")
        if not isinstance(response.get("txStatus"), str) or not response["txStatus"]:
            raise ValueError("Arcade response has no transaction status")
    outcome = {200: "reported", 404: "not_found"}.get(code, "unavailable")
    return {**_observation(code, response, outcome), "txid": txid}


def describe_fixture():
    """Describe the original unsigned, zero-value EF example entirely in memory."""
    parent = Transaction((Input(sha256(b"spv-token/arcade/offline-fixture").digest(), 0),), (Output(0, b"\x00"),))
    tx = Transaction((Input(parent.txid_wire(), 0),), (Output(0, b"\x6a"),))
    raw = tx.serialize()
    txid, extended = extended_transaction(raw, (parent.serialize(),))
    return {"schema": "spv-token.testnet-arcade-fixture/1", "network": "testnet", "transport": "offline-fixture",
            "txid": txid, "standard_bytes": len(raw), "extended_bytes": len(extended),
            "extended_sha256": sha256(extended).hexdigest(), "public_post": "not_run"}
