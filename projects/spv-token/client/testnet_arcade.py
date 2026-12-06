"""BSV Testnet Arcade transport and broadcaster observations."""

from hashlib import sha256
import json
import re
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from shared.transaction import Input, Output, Transaction, compact


ENDPOINT = "https://arcade-v2-testnet-us-1.bsvblockchain.tech"
TX_PATH = re.compile(r"/tx/[0-9a-f]{64}")
EF_MARKER = bytes.fromhex("0000000000ef")
MAX_JSON = 1 << 20


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def public_get(request):
    if (request.get_method() != "GET" or request.data is not None
            or not request.full_url.startswith(ENDPOINT + "/")
            or (request.selector != "/policy" and TX_PATH.fullmatch(request.selector) is None)):
        raise ValueError("public Arcade transport only supports policy and status on BSV Testnet")
    try:
        response = build_opener(NoRedirect()).open(request, timeout=10)
    except HTTPError as error:
        response = error
    with response:
        body = response.read(MAX_JSON + 1)
        if len(body) > MAX_JSON:
            raise ValueError("Arcade response exceeds the JSON size limit")
        return response.code, body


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


def request_json(path, transport, *, body=None):
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/octet-stream"
    request = Request(ENDPOINT + path, data=body, headers=headers, method="GET" if body is None else "POST")
    code, raw = transport(request)
    response = json.loads(raw)
    if not isinstance(response, dict):
        raise ValueError("expected an Arcade JSON object")
    return code, response


def observation(code, response, outcome, *, transport, txid=None):
    result = {"schema": "spv-token.testnet-arcade/1", "network": "testnet", "endpoint": ENDPOINT,
              "transport": transport, "evidence": "broadcaster-only", "outcome": outcome,
              "http_status": code, "arcade_response": response}
    if txid is not None:
        result["txid"] = txid
    return result


def policy(transport=public_get, *, source="public-get"):
    code, response = request_json("/policy", transport)
    if code != 200:
        return observation(code, response, "unavailable", transport=source)
    settings = response.get("policy")
    fee = settings.get("miningFee") if isinstance(settings, dict) else None
    if (not isinstance(fee, dict) or type(fee.get("satoshis")) is not int or fee["satoshis"] < 0
            or type(fee.get("bytes")) is not int or fee["bytes"] < 1
            or type(settings.get("standardFormatSupported")) is not bool):
        raise ValueError("invalid Arcade policy response")
    return observation(code, response, "reported", transport=source)


def check_status(response, txid):
    if response.get("txid") != txid:
        raise ValueError("Arcade response txid does not match the requested transaction")
    if not isinstance(response.get("txStatus"), str) or not response["txStatus"]:
        raise ValueError("Arcade response has no transaction status")


def status(txid, transport=public_get, *, source="public-get"):
    if TX_PATH.fullmatch(f"/tx/{txid}") is None:
        raise ValueError("expected a lowercase 64-character BSV txid")
    code, response = request_json(f"/tx/{txid}", transport)
    if code == 200:
        check_status(response, txid)
    outcome = {200: "reported", 404: "not_found"}.get(code, "unavailable")
    return observation(code, response, outcome, transport=source, txid=txid)


def submit_fixture(raw, parents, transport):
    txid, ef = extended_transaction(raw, parents)
    code, response = request_json("/tx", transport, body=ef)
    if code == 202:
        check_status(response, txid)
    elif "txid" in response and response["txid"] != txid:
        raise ValueError("Arcade response txid does not match the requested transaction")
    outcome = {202: "acknowledged", 400: "submission_error"}.get(code, "unavailable")
    return observation(code, response, outcome, transport="offline-fixture", txid=txid)


def replay_fixture():
    """Replay request envelopes using an unsigned output locked with OP_FALSE."""
    parent = Transaction((Input(sha256(b"spv-token/arcade/offline-fixture").digest(), 0),), (Output(0, b"\x00"),))
    tx = Transaction((Input(parent.txid_wire(), 0),), (Output(0, b"\x6a"),))
    txid = tx.txid()
    replies = {
        ("GET", "/policy"): (200, {"policy": {"miningFee": {"satoshis": 1, "bytes": 1000},
                                              "standardFormatSupported": False}}),
        ("POST", "/tx"): (202, {"txid": txid, "status": 202, "txStatus": "RECEIVED"}),
        ("GET", f"/tx/{txid}"): (200, {"txid": txid, "txStatus": "SEEN_ON_NETWORK"}),
    }
    requests = []

    def local(request):
        method, path = request.get_method(), request.selector
        code, response = replies[(method, path)]
        record = {"method": method, "path": path, "url": request.full_url}
        if request.data is not None:
            record.update(content_type=request.get_header("Content-type"), bytes=len(request.data),
                          sha256=sha256(request.data).hexdigest())
        requests.append(record)
        return code, json.dumps(response).encode("ascii")

    terms = policy(local, source="offline-fixture")
    submitted = submit_fixture(tx.serialize(), (parent.serialize(),), local)
    tracked = status(txid, local, source="offline-fixture")
    return {"schema": "spv-token.testnet-arcade-fixture/1", "network": "testnet", "endpoint": ENDPOINT,
            "transport": "offline-fixture", "public_post": "not_run", "txid": txid, "requests": requests,
            "policy": terms, "submission": submitted, "status": tracked}
