"""Read BSV Desktop and preview one Charter demonstration without wallet writes."""

from hashlib import sha256
import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from charter_two_slot_case import BUILD, RECOGNIZE, two_slot_template_probe
from lifecycle import integer, public_key, wire
from managed_issuance import DeploymentPrepared, p2pkh
from proof_lineage import parse_outpoint
from shared.script import asm, push
from shared.transaction import Input, Output, Transaction
from testnet_fee_budget import DEFAULT_MARGIN_BYTES, MAX_SATOSHIS, build_budget
from testnet_rpc import fee_at_floor


PORT = 3321
ORIGIN = "http://localhost"
WALLET_READS = frozenset(("getNetwork", "isAuthenticated", "getVersion", "listOutputs", "getPublicKey"))
PAGE_SIZE = 100
MAX_RESPONSE = 1 << 20
# Allow direct pushes of a DER signature with its sighash byte and an uncompressed key.
MAX_P2PKH_UNLOCK_BYTES = 140
CAPITAL_KEY = {"protocolID": [1, "spv token funding"], "keyID": "foundry charter preview v1",
               "counterparty": "self", "forSelf": True}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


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


def require_wallet_network(read, network):
    if network not in ("testnet", "mainnet"):
        raise ValueError("select BSV Testnet or Mainnet explicitly")
    if read("getNetwork").get("network") != network:
        raise ValueError(f"switch BSV Desktop to BSV {network.title()} before running the demo")


def _funding_parent(outpoint, parent_raw):
    txid, vout = parse_outpoint(outpoint)
    parent = Transaction.parse(parent_raw)
    if parent.txid_wire() != txid or vout >= len(parent.outputs):
        raise ValueError("parent transaction does not contain the requested funding outpoint")
    coin = parent.outputs[vout]
    if len(coin.script) != 25 or coin.script[:3] != b"\x76\xa9\x14" or coin.script[-2:] != b"\x88\xac":
        raise ValueError("Desktop staging requires an ordinary P2PKH output")
    return Input(txid, vout), coin


def match_funding(read, outpoint, parent_raw):
    """Select an ordinary funding coin that the Testnet wallet reports as spendable."""
    txin, coin = _funding_parent(outpoint, parent_raw)
    require_wallet_network(read, "testnet")
    if read("isAuthenticated").get("authenticated") is not True:
        raise ValueError("open and unlock BSV Desktop before running the demo")
    version = read("getVersion")["version"]
    if not isinstance(version, str) or not version:
        raise ValueError("BSV Desktop did not return a wallet version")
    item = wallet_output(read, f"{txin.txid[::-1].hex()}.{txin.vout}")
    if integer(item["satoshis"]) != coin.value or wire(item["lockingScript"]) != coin.script:
        raise ValueError("BSV Desktop's funding amount or lock differs from the exact parent output")
    return txin, coin, version


def _funding_report(txin, coin, parent_raw):
    return {
        "outpoint": f"{txin.txid[::-1].hex()}:{txin.vout}", "satoshis": coin.value,
        "locking_script": coin.script.hex(), "parent_sha256": sha256(parent_raw).hexdigest(),
        "output_sha256": sha256(coin.serialize()).hexdigest(),
    }


def inspect_snapshot(snapshot, outpoint, parent_raw):
    """Match an exact output to saved BRC-100 results without querying Desktop."""
    if not isinstance(snapshot, dict):
        raise ValueError("expected an object of saved Desktop results")

    def read(method, arguments=None):
        result = snapshot.get(method)
        if method == "listOutputs":
            offset = str(arguments["offset"])
            result = result.get(offset) if isinstance(result, dict) else None
            if result is None:
                raise ValueError(f"saved Desktop listOutputs response is missing offset {offset}")
        if not isinstance(result, dict) or result.get("isError"):
            raise ValueError(f"saved Desktop response does not contain a successful {method} result")
        return result

    txin, coin, version = match_funding(read, outpoint, parent_raw)
    return {
        "schema": "foundry.charter-desktop-inspect/1",
        "wallet_evidence": "saved-wallet-snapshot",
        "wallet_network": "testnet", "wallet_version": version, "wallet_reports_spendable": True,
        "funding": _funding_report(txin, coin, parent_raw),
        "chain_inclusion": "unchecked", "current_spend": "unknown",
    }


def preview(read, outpoint, parent_raw, archive, *, capital, fee, max_budget, source="desktop-loopback"):
    """Match one wallet coin and preview ordinary tBSV staging alongside an archived template."""
    capital = integer(capital, minimum=1)
    fee = integer(fee, minimum=1)
    max_budget = integer(max_budget, minimum=1)
    debit = capital + fee
    if debit > max_budget:
        raise ValueError("capital plus fee exceeds the explicit budget")

    txin, coin, version = match_funding(read, outpoint, parent_raw)
    if coin.value <= debit:
        raise ValueError("selected funding cannot cover staging, fee and retained change")
    destination = p2pkh(public_key(read("getPublicKey", CAPITAL_KEY)["publicKey"]))
    staging = Transaction((txin,), (Output(capital, destination), Output(coin.value - debit, coin.script)))
    raw = staging.serialize()

    adapter, cases, evidence = two_slot_template_probe(archive)
    templates = {}
    for capability in (BUILD, RECOGNIZE):
        request, expected = cases[capability]
        actual = adapter.dispatch(*capability, request)
        if dict(actual.original) != expected:
            raise ValueError(f"archived Charter {capability[0]} differs from approved output")
        templates[capability[0]] = actual.status
    return {
        "schema": "foundry.charter-desktop-preview/1", "wallet_network": "testnet", "transport": source,
        "wallet_version": version, "wallet_read": "available",
        "funding": _funding_report(txin, coin, parent_raw),
        "unsigned_staging": {
            "scope": "ordinary-tbsv", "transaction_hex": raw.hex(), "sha256": sha256(raw).hexdigest(),
            "capital_satoshis": capital, "fee_satoshis": fee, "max_budget_satoshis": max_budget,
            "change_satoshis": coin.value - debit,
        },
        "charter_reference": {
            **evidence, "source": "archived-regtest", "profile_sha256": adapter.pin.profile_sha256,
            "artifact_sha256": adapter.pin.artifact_sha256, **templates,
        },
        "authorization": "not_requested", "signing": "not_run", "publication": "not_run",
        "testnet_receipt": "not_verified", "testnet_inclusion": "unknown",
    }


def preview_setup(outpoint, parent_raw, capital_public_key, measured, *, rate, margin, max_budget):
    """Stage the historical Demo-70 capital split using caller-supplied local inputs."""
    txin, coin = _funding_parent(outpoint, parent_raw)
    available = integer(coin.value, minimum=1, maximum=MAX_SATOSHIS)
    max_budget = integer(max_budget, minimum=1, maximum=MAX_SATOSHIS)
    capital = p2pkh(public_key(capital_public_key))
    budget = build_budget(measured, rate, margin)
    count = len(measured["operator_operations"])
    anchor = budget["issuance_anchor_satoshis"] + budget["issuance_anchor_funding_fee_satoshis"]
    verifier = budget["companion_satoshis"] + budget["companion_funding_fee_satoshis"]
    fee = budget["setup_fee_satoshis"]
    debit = anchor + count * verifier + fee
    if debit > max_budget:
        raise ValueError("setup allocations plus fee exceed the explicit budget")
    if debit >= available:
        raise ValueError("selected funding cannot cover setup, fee and a positive reserve")

    staged = [("anchor-capital", Output(anchor, capital))]
    staged.extend((f"verifier-capital-{i + 1}", Output(verifier, capital)) for i in range(count))
    staged.append(("wallet-reserve", Output(available - debit, coin.script)))
    staged.append(("marker", Output(0, asm("OP_0 OP_RETURN") + push(b"SPV Token Demo-70 managed testnet"))))
    candidate = Transaction((txin,), tuple(output for _, output in staged))
    signed_size_bound = len(candidate.with_script(0, bytes(MAX_P2PKH_UNLOCK_BYTES)).serialize())
    if fee < fee_at_floor(signed_size_bound, rate):
        raise ValueError("setup fee is below the signed-size estimate; increase the byte margin")

    return {
        "schema": "foundry.charter-desktop-setup-preview/1",
        "budget_basis": "saved-test-only-budget-input", "measurement_profile_sha256": measured["profile_sha256"],
        "funding": _funding_report(txin, coin, parent_raw),
        "chain_inclusion": "unchecked", "current_spend": "unknown",
        "satoshis_per_kb": rate, "size_margin_bytes": margin, "budget": budget,
        "max_budget_satoshis": max_budget, "debit_satoshis": debit, "fee_satoshis": fee,
        "max_signed_bytes": signed_size_bound, "unsigned_transaction": candidate.serialize().hex(),
        "outputs": [{"vout": vout, "role": role, "satoshis": output.value, "locking_script": output.script.hex()}
                    for vout, (role, output) in enumerate(staged)],
    }


def preview_managed_funding(policy, intent, *, max_budget, read=None):
    """Preview the managed profile's native anchor or verifier funding action."""
    if read is not None and policy.get("network") != "testnet":
        raise ValueError("a Desktop funding check requires a locally selected managed Testnet policy")
    max_budget = integer(max_budget, minimum=1)
    plan = DeploymentPrepared.build(policy, "fund", intent)
    txin, = plan.transaction.inputs
    previous = plan.parent.outputs[txin.vout]
    if previous.value > max_budget:
        raise ValueError("the selected no-change funding output exceeds the explicit budget")
    outpoint = f"{plan.parent.txid()}:{txin.vout}"
    parent_raw = plan.parent.serialize()
    wallet = None
    if read is not None:
        _, _, version = match_funding(read, outpoint, parent_raw)
        wallet = {"network": "testnet", "version": version, "reports_spendable": True}
    return {
        "schema": "foundry.charter-desktop-managed-funding/1",
        "network": policy["network"],
        "destination": intent["destination"],
        "funding": {"outpoint": outpoint, "satoshis": previous.value,
                    "parent_sha256": sha256(parent_raw).hexdigest()},
        "max_budget_satoshis": max_budget, "wallet": wallet,
        "signing": plan.signer_request(), "proving": plan.proving_request(),
        "authorization": "not_requested", "publication": "not_run",
    }


def fixture(archive):
    public_key_bytes = bytes.fromhex("0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")
    lock = p2pkh(public_key_bytes)
    parent = Transaction((Input(sha256(b"foundry/desktop/fixture").digest(), 0),), (Output(10_000, lock),))
    replies = {
        "getNetwork": {"network": "testnet"}, "isAuthenticated": {"authenticated": True},
        "getVersion": {"version": "fixture-desktop"}, "getPublicKey": {"publicKey": public_key_bytes.hex()},
        "listOutputs": {"totalOutputs": 1, "outputs": [
            {"outpoint": f"{parent.txid()}.0", "satoshis": 10_000, "lockingScript": lock.hex(), "spendable": True},
        ]},
    }
    return preview(lambda method, _=None: replies[method], f"{parent.txid()}:0", parent.serialize(), archive,
                   capital=2_000, fee=100, max_budget=2_100, source="offline-fixture")


def add_arguments(parser):
    commands = parser.add_subparsers(dest="desktop_command", required=True)
    offline = commands.add_parser("fixture", help="run the pinned sample without contacting a wallet")
    inspect = commands.add_parser("inspect", help="match an outpoint against saved Testnet Desktop results")
    inspect.add_argument("--snapshot", type=Path, required=True, help="JSON with saved BRC-100 read results")
    inspect.add_argument("--output", type=Path)
    stage = commands.add_parser("preview", help="read the local Testnet wallet and preview unsigned staging")
    setup = commands.add_parser("prepare-setup", help="preview the Demo-70 capital split using local inputs")
    setup.add_argument("--capital-public-key", required=True, help="locally selected compressed public key in hex")
    setup.add_argument("--measurements", type=Path, required=True, help="saved test-only Demo-70 budget report")
    setup.add_argument("--satoshis-per-kb", type=int, required=True)
    setup.add_argument("--size-margin-bytes", type=int, default=DEFAULT_MARGIN_BYTES)
    setup.add_argument("--max-budget-satoshis", type=int, required=True)
    setup.add_argument("--output", type=Path)
    managed = commands.add_parser("managed-funding", help="preview native funding for a selected managed policy")
    managed.add_argument("--policy", type=Path, required=True)
    managed.add_argument("--intent", type=Path, required=True)
    managed.add_argument("--max-budget-satoshis", type=int, required=True)
    managed.add_argument("--check-wallet", action="store_true", help="match the exact input in the local Testnet wallet")
    managed.add_argument("--output", type=Path)
    for command in (inspect, stage, setup):
        command.add_argument("--outpoint", required=True, help="wallet funding outpoint as txid:vout")
        command.add_argument("--parent-hex", required=True, type=Path,
                             help="file with the original funding transaction hex")
    for name in ("capital", "fee", "max-budget"):
        stage.add_argument(f"--{name}-satoshis", type=int, required=True)
    for command in (offline, stage):
        command.add_argument("--archive", type=Path, help="alternate copy of the pinned Two-Slot archive")
        command.add_argument("--output", type=Path)


def run_command(args, project):
    if args.desktop_command == "inspect":
        snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
        raw = wire(args.parent_hex.read_text(encoding="ascii").strip())
        return inspect_snapshot(snapshot, args.outpoint, raw)
    if args.desktop_command == "prepare-setup":
        measured = json.loads(args.measurements.read_text(encoding="utf-8"))
        raw = wire(args.parent_hex.read_text(encoding="ascii").strip())
        return preview_setup(args.outpoint, raw, args.capital_public_key, measured, rate=args.satoshis_per_kb,
                             margin=args.size_margin_bytes, max_budget=args.max_budget_satoshis)
    if args.desktop_command == "managed-funding":
        policy = json.loads(args.policy.read_text(encoding="utf-8"))
        intent = json.loads(args.intent.read_text(encoding="utf-8"))
        read = DesktopWallet().read if args.check_wallet else None
        return preview_managed_funding(policy, intent, max_budget=args.max_budget_satoshis, read=read)
    archive = args.archive or project / "fixtures/two-slot-lifecycle-regtest"
    if args.desktop_command == "fixture":
        return fixture(archive)
    raw = wire(args.parent_hex.read_text(encoding="ascii").strip())
    return preview(DesktopWallet().read, args.outpoint, raw, archive, capital=args.capital_satoshis,
                   fee=args.fee_satoshis, max_budget=args.max_budget_satoshis)
