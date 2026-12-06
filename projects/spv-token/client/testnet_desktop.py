"""Observe a local BSV Desktop wallet and preview managed Demo-70 funding."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from operator_values import fee_at_floor, integer, p2pkh, parse_outpoint, public_key, read, wire, write
from shared.script import asm, push
from shared.transaction import Input, Output, Transaction, hash256, preimage_all
from testnet_arcade import NoRedirect
from testnet_fee_budget import DEFAULT_MARGIN_BYTES, build_budget, sampled_fee_floor


PORT = 3321
ORIGIN = "http://localhost"
WALLET_READS = frozenset(("getNetwork", "isAuthenticated", "getVersion", "listOutputs", "getPublicKey"))
PAGE_SIZE = 100
MAX_RESPONSE = 1 << 20
CAPITAL_KEY = {"protocolID": [1, "spv token funding"], "keyID": "demo70 testnet capital v1",
               "counterparty": "self", "forSelf": True}
# A direct push of the DER signature and sighash byte, plus an uncompressed public key.
MAX_P2PKH_UNLOCK_BYTES = 140


class DesktopWallet:
    """The local BRC-100 JSON substrate, restricted to the demo's read methods."""

    def __init__(self, port=PORT):
        self.endpoint = f"http://localhost:{integer(port, minimum=1, maximum=65535)}"
        self.http = build_opener(ProxyHandler({}), NoRedirect())

    def read(self, method, arguments=None):
        if method not in WALLET_READS:
            raise ValueError("the Desktop demo only calls read methods")
        request = Request(f"{self.endpoint}/{method}", data=json.dumps(arguments or {}).encode("utf-8"),
                          headers={"Accept": "application/json", "Content-Type": "application/json",
                                   "Origin": ORIGIN, "Originator": ORIGIN}, method="POST")
        # Allow time for a local wallet to display and accept a read permission request.
        try:
            with self.http.open(request, timeout=120) as response:
                raw = response.read(MAX_RESPONSE + 1)
        except HTTPError as error:
            raise ValueError(f"BSV Desktop refused {method} (HTTP {error.code})") from error
        except (URLError, TimeoutError, OSError) as error:
            raise ValueError(f"could not read {method} from BSV Desktop on {self.endpoint}: {error}") from error
        if len(raw) > MAX_RESPONSE:
            raise ValueError("BSV Desktop response exceeds the read size limit")
        try:
            result = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f"BSV Desktop returned invalid JSON for {method}") from error
        if not isinstance(result, dict) or result.get("isError"):
            raise ValueError(f"BSV Desktop did not return a {method} result")
        return result


def wallet_output(read, outpoint):
    offset = 0
    while True:
        page = read("listOutputs", {"basket": "default", "include": "locking scripts",
                                    "limit": PAGE_SIZE, "offset": offset})
        total = integer(page["totalOutputs"])
        outputs = page["outputs"]
        if not isinstance(outputs, list) or len(outputs) > PAGE_SIZE or any(
                not isinstance(row, dict) for row in outputs):
            raise ValueError("BSV Desktop returned an invalid output list")
        matches = [row for row in outputs if row.get("outpoint") == outpoint]
        if matches:
            if len(matches) != 1 or matches[0].get("spendable") is not True:
                raise ValueError("BSV Desktop does not report the selected output as spendable")
            return matches[0]
        offset += len(outputs)
        if not outputs or offset >= total:
            raise ValueError("the selected outpoint is absent from BSV Desktop's spendable outputs")


def funding_plan(txin, source, capital, measured, rate, margin):
    budget = build_budget(measured, rate, margin)
    proof_count = len(measured["operator_operations"])
    anchor = budget["issuance_anchor_satoshis"] + budget["issuance_anchor_funding_fee_satoshis"]
    companion = budget["companion_satoshis"] + budget["companion_funding_fee_satoshis"]
    setup_fee = budget["setup_fee_satoshis"]
    required = anchor + proof_count * companion + setup_fee
    if source.value <= required:
        raise ValueError(f"need more than {required} satoshis to stage the deployment and reserve")
    reserve = source.value - required
    output_lock = p2pkh(capital)
    allocations = (Output(anchor, output_lock), *((Output(companion, output_lock),) * proof_count))
    outputs = (*allocations, Output(reserve, source.script),
               Output(0, asm("OP_0 OP_RETURN") + push(b"SPV Token Demo-70 managed testnet")))
    tx = Transaction((txin,), outputs)
    signed_size_bound = len(tx.with_script(0, bytes(MAX_P2PKH_UNLOCK_BYTES)).serialize())
    if setup_fee < fee_at_floor(signed_size_bound, rate):
        raise ValueError("setup fee falls below the estimated signed size; increase the byte margin")
    roles = ["anchor-capital", *(f"verifier-capital-{i + 1}" for i in range(proof_count)), "wallet-reserve", "marker"]
    return {"scope": "unsigned-funding-setup", "capital_public_key": capital.hex(),
            "desktop_key_request": CAPITAL_KEY, "budget": budget,
            "satoshis_per_kb": rate, "size_margin_bytes": margin, "required_satoshis_before_reserve": required,
            "fee_satoshis": setup_fee, "max_signed_bytes": signed_size_bound,
            "unsigned_transaction": tx.serialize().hex(),
            "forkid_all_digest": hash256(preimage_all(tx, 0, source.value, source.script)).hex(),
            "outputs": [{"vout": index, "role": role, "satoshis": out.value, "locking_script": out.script.hex()}
                        for index, (role, out) in enumerate(zip(roles, outputs, strict=True))]}


def run_demo(read, outpoint, parent_raw, *, plan=None, source="bsv-desktop-loopback"):
    txid_wire, index = parse_outpoint(outpoint)
    parent = Transaction.parse(parent_raw)
    if parent.txid_wire() != txid_wire or index >= len(parent.outputs):
        raise ValueError("parent transaction does not contain the requested funding outpoint")
    coin = parent.outputs[index]
    if (len(coin.script) != 25 or coin.script[:3] != bytes.fromhex("76a914")
            or coin.script[-2:] != bytes.fromhex("88ac")):
        raise ValueError("the Desktop funding demo requires a P2PKH output")
    if read("getNetwork").get("network") != "testnet":
        raise ValueError("switch BSV Desktop to BSV Testnet before running the demo")
    if read("isAuthenticated").get("authenticated") is not True:
        raise ValueError("open and unlock BSV Desktop before running the demo")
    wallet_version = read("getVersion")["version"]
    if not isinstance(wallet_version, str) or not wallet_version:
        raise ValueError("BSV Desktop did not return a wallet version")
    item = wallet_output(read, f"{parent.txid()}.{index}")
    if integer(item["satoshis"]) != coin.value or wire(item.get("lockingScript")) != coin.script:
        raise ValueError("BSV Desktop's funding amount or lock differs from the exact parent output")
    prepared = None
    if plan is not None:
        capital = public_key(read("getPublicKey", CAPITAL_KEY)["publicKey"])
        prepared = funding_plan(Input(txid_wire, index), coin, capital, *plan)
    return {"schema": "spv-token.testnet-desktop-demo/1", "network": "testnet", "transport": source,
            "wallet_version": wallet_version, "funding": {"outpoint": f"{parent.txid()}:{index}",
                "satoshis": coin.value, "parent_sha256": sha256(parent_raw).hexdigest(),
                "locking_script": coin.script.hex(), "wallet_reports_spendable": True},
            "setup": prepared, "chain_inclusion": "unchecked", "signing": "not_run", "broadcast": "not_run"}


def fixture():
    """Run the same workflow with an inert parent, a synthetic wallet and a measured-size sample."""
    key = bytes.fromhex("0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")
    parent = Transaction((Input(sha256(b"spv-token/desktop-demo/fixture").digest(), 0),),
                         (Output(10_000_000, p2pkh(key)),))
    calls = []
    replies = {"getNetwork": {"network": "testnet"}, "isAuthenticated": {"authenticated": True},
               "getVersion": {"version": "fixture-desktop"},
               "listOutputs": {"totalOutputs": 1, "outputs": [{"outpoint": f"{parent.txid()}.0",
                   "satoshis": parent.outputs[0].value, "lockingScript": parent.outputs[0].script.hex(),
                   "spendable": True}]},
               "getPublicKey": {"publicKey": key.hex()}}

    def read(method, arguments=None):
        calls.append(method)
        return replies[method]

    profile = {"id": "demo-70-issued-proof-managed-p2pkh-budget-v1", "approval": "test-only",
               "previous_satoshis": 3_000, "proof_funding_satoshis": 200_000}
    settlements = {"first-payment": 289310, "freeze-carol": 287876, "unfreeze-carol": 287875,
                   "restored-holder-transfer": 287907}
    sizes = {"setup": 475, "issuance-anchor": 744, "genesis-right": 1481, "authorized-mint": 2299,
             **{f"proof-funding-{i + 1}": 283115 for i in range(len(settlements))}, **settlements}
    evidence = {"chain_inclusion": "isolated-regtest-confirmed", "profile": profile,
                "profile_sha256": sha256(json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
                "operator_operations": {name: f"{name}.json" for name in settlements},
                "node": {"transactions": {name: {"bytes": size, "fee_satoshis": 200100 if name in settlements else 1_000}
                                          for name, size in sizes.items()}}}
    result = run_demo(read, f"{parent.txid()}:0", parent.serialize(),
                      plan=(evidence, 1_000, 1_024), source="offline-fixture")
    return {**result, "wallet_methods": calls}


def add_arguments(parser):
    commands = parser.add_subparsers(dest="desktop_command", required=True)
    offline = commands.add_parser("fixture", help="run the unsigned demo with an inert wallet fixture")
    inspect = commands.add_parser("inspect", help="check an exact funding outpoint in the local wallet")
    setup = commands.add_parser("prepare-setup", help="preview the unsigned Demo-70 staging transaction")
    for command in (inspect, setup):
        command.add_argument("--outpoint", required=True, help="funding transaction ID and output index as txid:vout")
        command.add_argument("--parent-hex", required=True, type=Path, help="file containing the funding transaction hex")
    for command in (offline, inspect, setup):
        command.add_argument("--output", type=Path)
    setup.add_argument("--evidence", required=True, type=Path, help="the mined managed continuation report")
    fee = setup.add_mutually_exclusive_group(required=True)
    fee.add_argument("--satoshis-per-kb", type=int, help="explicit target fee floor")
    fee.add_argument("--preflight", type=Path, help="node preflight report with observed fees")
    setup.add_argument("--size-margin-bytes", type=int, default=DEFAULT_MARGIN_BYTES)


def run_command(args):
    if args.desktop_command == "fixture":
        return fixture()
    plan = None
    if args.desktop_command == "prepare-setup":
        rate = sampled_fee_floor(read(args.preflight)) if args.preflight else args.satoshis_per_kb
        plan = (read(args.evidence), rate, args.size_margin_bytes)
    raw = wire(args.parent_hex.read_text(encoding="ascii").strip())
    return run_demo(DesktopWallet().read, args.outpoint, raw, plan=plan)


def main(arguments):
    parser = argparse.ArgumentParser(prog="spv-token testnet-desktop", description=__doc__)
    add_arguments(parser)
    args = parser.parse_args(arguments)
    try:
        write(args.output, run_command(args))
    except (ImportError, OSError, KeyError, TypeError, ValueError) as error:
        print(f"spv-token: {error}", file=sys.stderr)
        return 1
    return 0
