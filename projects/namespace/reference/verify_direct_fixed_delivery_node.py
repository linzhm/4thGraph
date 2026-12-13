"""Mine a same-policy Path, OPEN, minimum BID and SETTLE on isolated regtest."""

from argparse import ArgumentParser, ArgumentTypeError
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from namespace_project._fixture import _key, sign_digest
from namespace_project.direct_fixed_bid import SIGHASH, _pair_state, payments, prepare_bid, script, tx
from namespace_project.direct_fixed_delivery import free_output, prepare_open, prepare_settle
from namespace_project.direct_fixed_evidence import confirmed_event, export
from namespace_project.direct_fixed_source import RESERVE, TERM_FIXTURE, DirectFixedSource, compile_source
from namespace_project.path import CharacterPath, PathState, compile_path
from verify_node import IMAGE, NODE_ARGS, node

PROFILE = Path(__file__).parent / "fixtures/direct-fixed-experiment/public-profile.json"
BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
PATH_FEE = 50_000
OPEN_FEE = 120_000
BID_FEE = 180_000
SETTLE_FEE = 100_000
MAX_PARTICIPANTS = 32


def regtest_address(keyhash):
    payload = b"\x6f" + keyhash
    number = int.from_bytes(payload + tx.hash256(payload)[:4], "big")
    digits = []
    while number:
        number, digit = divmod(number, 58)
        digits.append(BASE58[digit])
    return "".join(reversed(digits))


def mine(rpc, address, count=1):
    blocks = json.loads(rpc("generatetoaddress", count, address))
    if len(blocks) != count or blocks[-1] != rpc("getbestblockhash"):
        raise ValueError("node did not select the generated block")
    return blocks[-1]


def confirm(rpc, address, name, candidate, parents, *, events):
    previous_total = 0
    for item, parent in zip(candidate.inputs, parents, strict=True):
        if item.txid != parent.txid_wire() or not 0 <= item.vout < len(parent.outputs):
            raise ValueError(f"{name} did not spend its supplied previous output")
        previous_total += parent.outputs[item.vout].value
    raw = candidate.serialize()
    result = subprocess.run(
        ["container", "exec", "--interactive", rpc.container_id, "bitcoin-cli", "-regtest",
         "-datadir=/data", "-stdin", "sendrawtransaction"],
        input=raw.hex() + "\n", text=True, capture_output=True, timeout=90,
    )
    if result.returncode:
        raise ValueError(f"{name} broadcast rejected: {result.stderr.strip()}")
    if result.stdout.strip() != candidate.txid():
        raise ValueError(f"{name} node transaction ID differs")
    block_hash = mine(rpc, address)
    block = json.loads(rpc("getblock", block_hash, 1))
    if candidate.txid() not in block["tx"]:
        raise ValueError(f"{name} was not confirmed in the generated block")
    if events is not None:
        events[name] = confirmed_event(rpc, raw, block_hash, block["tx"], candidate.txid())
    return {
        "operation": name,
        "height": block["height"],
        "block": block_hash,
        "txid": candidate.txid(),
        "inputs": [f"{item.txid[::-1].hex()}:{item.vout}" for item in candidate.inputs],
        "transaction_bytes": len(raw),
        "output_count": len(candidate.outputs),
        "script_sig_bytes": [len(item.script) for item in candidate.inputs],
        "fee_sats": previous_total - sum(out.value for out in candidate.outputs),
    }


def sign_sponsor(_parent, _candidate, _index, digest):
    return script.push(sign_digest(_key(7)[0], digest))


def auction_quotes(policy, participants):
    if type(participants) is not int or not 1 <= participants <= MAX_PARTICIPANTS:
        raise ValueError(f"fixture participant count must be in 1..{MAX_PARTICIPANTS}")
    quotes = [policy.price_floor]
    for _ in range(participants - 1):
        prior = quotes[-1]
        quotes.append(prior + (prior + 15) // 16)
    return quotes


def fund_path(policy, path, previous, vout, label, *, extra_funding=(), participants=2):
    miner, miner_public, miner_hash = _key(1)
    _, sponsor_public, _ = _key(7)
    quotes = auction_quotes(policy, participants)
    funding_script = payments.p2pk_lock(sponsor_public)
    values = (RESERVE + path.path_amount + PATH_FEE,) * len(label) + (
        quotes[0] + OPEN_FEE, *(quote + BID_FEE for quote in quotes[1:]), SETTLE_FEE, *extra_funding,
    )
    outputs = (path.path(PathState()),) + tuple(tx.Output(value, funding_script) for value in values)
    spent = previous.outputs[vout]
    tx_inputs = (tx.Input(previous.txid_wire(), vout),)
    change_lock = payments.p2pkh_lock(miner_hash)
    sizing = tx.Transaction(tx_inputs, outputs + (tx.Output(0, change_lock),))
    # Allow 108 bytes for the signed P2PKH input and meet the fixture's
    # 500 sat/kB mining floor even when funding many separate bids.
    fee = max(1_000, (len(sizing.serialize()) + 109) // 2)
    change = spent.value - sum(output.value for output in outputs) - fee
    candidate = tx.Transaction(tx_inputs, outputs + (tx.Output(change, change_lock),))
    digest = tx.hash256(tx.preimage_forkid(candidate, 0, spent.value, spent.script, SIGHASH))
    return candidate.with_script(0, script.push(sign_digest(miner, digest)) + script.push(miner_public))


def allocate_path(rpc, address, policy, path, root, label, *, events, prefix=""):
    parent, path_index, confirmed = root, 0, []
    for sponsor_index, char in enumerate(label, 1):
        unsigned = path.candidate(parent, path_index, root, sponsor_index, char)
        signed = path.sign(unsigned, parent, root, char, sign_sponsor, min_fee=PATH_FEE, max_fee=PATH_FEE)
        confirmed.append(confirm(rpc, address, prefix + "path_" + label[:sponsor_index],
                                 signed, (parent, root), events=events))
        parent, path_index = signed, 2
    if path.state(parent.outputs[2]).prefix != label.encode("ascii") or parent.outputs[0] != free_output(policy):
        raise ValueError("Path did not create the expected allocation")
    return parent, confirmed


def mine_auction(rpc, address, policy, allocated, root, label, *, opener, winner, initial_zone, final_zone,
                 gate_height, events, prefix="", before_open=None, wasm_auction=None, participants=2,
                 funding_vout=None):
    quotes = auction_quotes(policy, participants)
    leaders = [opener]
    if participants > 1:
        # These deterministic fixture keys are public. They control the bid
        # destinations, while the separate test sponsor supplies the funding.
        leaders.extend(_key(100 + step)[2] for step in range(1, participants - 1))
        leaders.append(winner)
    if len(set(leaders)) != participants:
        raise ValueError("fixture auction requires distinct bidders")
    if funding_vout is None:
        funding_vout = len(label) + 1
    build_open = prepare_open if wasm_auction is None else wasm_auction.construct_open
    opening = build_open(
        policy, allocated.serialize(), 0, root.serialize(), funding_vout, bidder=opener,
        zone=final_zone if participants == 1 else initial_zone,
        gate_height=gate_height, min_fee_sats=OPEN_FEE, max_fee_sats=OPEN_FEE,
    )
    if before_open is not None:
        before_open(opening.transaction)
    opened = opening.assemble(sign_sponsor)
    if [item.vout for item in opened.inputs] != [0, funding_vout]:
        raise ValueError("OPEN did not consume the allocated Free and opening funding")
    confirmed = [confirm(rpc, address, prefix + "open", opened, (allocated, root), events=events)]
    build_bid = prepare_bid if wasm_auction is None else wasm_auction.construct_bid
    predecessor, table = opened, opening.opening_table
    for number, (bidder, quote) in enumerate(zip(leaders[1:], quotes[1:], strict=True), 1):
        prior, prior_quote, _ = _pair_state(predecessor, policy)
        if quote != prior_quote + (prior_quote + 15) // 16:
            raise ValueError("fixture bid did not raise the actual predecessor by its minimum")
        zone = final_zone if number == participants - 1 else initial_zone
        sponsor_vout = funding_vout + number
        bid = build_bid(
            policy, predecessor.serialize(), root.serialize(), sponsor_vout, table,
            bidder=bidder, zone=zone, quote=quote, prefix_payees=policy.prefix_payees,
            min_fee_sats=BID_FEE, max_fee_sats=BID_FEE,
        )
        bid_tx = bid.transaction
        for index, witness in enumerate(bid.covenant_script_sigs):
            bid_tx = bid_tx.with_script(index, witness)
        bid_tx = bid_tx.with_script(2, sign_sponsor(root, bid.transaction, 2, bid.funding_digest))
        if [item.vout for item in bid_tx.inputs] != [0, 1, sponsor_vout]:
            raise ValueError("BID did not consume the preceding pair and its own funding")
        if bid_tx.outputs[2] != tx.Output(prior_quote, payments.p2pkh_lock(prior[33:53])):
            raise ValueError("BID did not compensate the actual previous leader")
        state, actual_quote, actual_gate = _pair_state(bid_tx, policy)
        if (state[1:33] != prior[1:33] or state[33:85] != bidder + zone
                or actual_quote != quote or actual_gate != gate_height):
            raise ValueError("BID successor differs from the planned round, leader, Zone or quote")
        operation = "bid" if number == 1 else f"bid_{number}"
        confirmed.append(confirm(rpc, address, prefix + operation, bid_tx, (predecessor, predecessor, root),
                                 events=events))
        predecessor, table = bid_tx, bid.successor_table

    build_settlement = prepare_settle if wasm_auction is None else wasm_auction.construct_settle
    settlement_vout = funding_vout + participants
    settlement = build_settlement(
        policy, predecessor.serialize(), root.serialize(), settlement_vout,
        min_fee_sats=SETTLE_FEE, max_fee_sats=SETTLE_FEE,
    )
    remaining = gate_height - 1 - confirmed[-1]["height"]
    if remaining > 0:
        mine(rpc, address, remaining)
    settled = settlement.assemble(sign_sponsor)
    if [item.vout for item in settled.inputs] != [0, 1, settlement_vout]:
        raise ValueError("SETTLE did not consume the final pair and settlement funding")
    confirmed.append(confirm(rpc, address, prefix + "settle", settled, (predecessor, predecessor, root), events=events))
    if confirmed[-1]["height"] != gate_height:
        raise ValueError("Lease was not delivered at the selected absolute gate")
    if [entry["fee_sats"] for entry in confirmed] != [OPEN_FEE, *([BID_FEE] * (participants - 1)), SETTLE_FEE]:
        raise ValueError("mined auction input and output values differ from approved fees")
    lease = json.loads(rpc("gettxout", settled.txid(), 0, "false"), parse_float=Decimal)
    if (lease["scriptPubKey"]["hex"] != settled.outputs[0].script.hex()
            or lease["value"] * 100_000_000 != RESERVE
            or lease["confirmations"] != 1):
        raise ValueError("node's confirmed Lease output differs from delivery")
    round_id = sha256(policy.domain + opened.inputs[0].outpoint() + gate_height.to_bytes(4, "little")).digest()
    if settled.outputs[0].script[2:87] != b"\x03" + round_id + leaders[-1] + final_zone:
        raise ValueError("delivered Lease does not bind the intended round, owner and Zone")
    return settled, predecessor, round_id, confirmed


@dataclass(frozen=True)
class Delivery:
    report: dict
    checkpoint: dict
    address: str
    policy: DirectFixedSource
    path: CharacterPath
    root: tx.Transaction
    settled: tx.Transaction


def deliver_mo(rpc, version, *, winner_zone_root, events, wasm_auction=None, participants=2,
               extra_funding=()):
    genesis = rpc("getblockhash", 0)
    profile = json.loads(PROFILE.read_bytes())
    if genesis != profile["chain_id"]:
        raise ValueError("fixture chain ID differs from the isolated node")
    payees = tuple(bytes.fromhex(item) for item in profile["prefix_payees"])
    policy = compile_source(bytes.fromhex(genesis), payees, price_floor=profile["price_floor"])
    quotes = auction_quotes(policy, participants)
    path = compile_path(free_output(policy))
    _, _, opener = _key(5)
    _, _, winner = _key(6)
    initial_zone = sha256(b"fixed-delivery-opening-zone").digest()
    final_zone = sha256(b"fixed-delivery-winning-zone").digest() if winner_zone_root is None else winner_zone_root
    address = regtest_address(_key(1)[2])
    initial_height = 101
    checkpoint = {"block_hash": mine(rpc, address, initial_height), "height": initial_height}
    raw_block = bytes.fromhex(rpc("getblock", rpc("getblockhash", 1), 0))
    if raw_block[80:81] != b"\x01":
        raise ValueError("expected a single coinbase transaction at height one")
    coinbase = tx.Transaction.parse(raw_block[81:])
    root = fund_path(policy, path, coinbase, 0, "mo", participants=participants, extra_funding=extra_funding)
    receipt = [confirm(rpc, address, "root", root, (coinbase,), events=events)]
    allocated, path_rows = allocate_path(rpc, address, policy, path, root, "mo", events=events)
    receipt.extend(path_rows)
    gate_height = receipt[-1]["height"] + max(8, participants + 6)
    settled, last_pair, round_id, auction_rows = mine_auction(
        rpc, address, policy, allocated, root, "mo", opener=opener, winner=winner,
        initial_zone=initial_zone, final_zone=final_zone, gate_height=gate_height, events=events,
        wasm_auction=wasm_auction, participants=participants,
    )
    receipt.extend(auction_rows)
    report = {
        "status": "pass", "scope": "isolated BSV regtest confirmation with raised node limits and an absolute gate",
        "node": version, "image": IMAGE, "node_arguments": list(NODE_ARGS), "chain": genesis,
        "label": "mo", "participants": participants, "opening_quote_sats": quotes[0],
        "winning_quote_sats": quotes[-1],
        "gate_height": gate_height, "lease_term_blocks": TERM_FIXTURE,
        "bid_payment_sats": [output.value for output in last_pair.outputs[2:]] if participants > 1 else [],
        "auction_script_sha256": sha256(policy.auction_code).hexdigest(),
        "lease_script_sha256": sha256(policy.lease_code).hexdigest(),
        "lease_outpoint": settled.txid() + ":0", "lease_round": round_id.hex(),
        "lease_owner_hash": (opener if participants == 1 else winner).hex(), "lease_zone": final_zone.hex(),
        "free_output_sha256d": tx.hash256(free_output(policy).serialize()).hex(),
        "confirmed": receipt,
    }
    if wasm_auction is not None:
        report["wasm_auction"] = {"manifest_sha256": wasm_auction.host.digest,
                                  "module_sha256": wasm_auction.host.package["module"]["sha256"],
                                  "operations": ["open", "bid", "settle"] if participants > 1 else ["open", "settle"],
                                  "domains": ["mo"]}
    return Delivery(report, checkpoint, address, policy, path, root, settled)


def exercise(rpc, version, *, winner_zone_root=None, evidence=None, view_out=None, on_delivery=None,
             wasm_auction=None):
    events = {} if evidence is not None else None
    delivered = deliver_mo(rpc, version, winner_zone_root=winner_zone_root, events=events, wasm_auction=wasm_auction)
    report = delivered.report
    receipt = report["confirmed"]
    settlement_height = receipt[-1]["height"]
    rows = receipt
    expiry_height = settlement_height + TERM_FIXTURE
    if on_delivery is not None:
        lifecycle = on_delivery(rpc, delivered.address, delivered.policy, delivered.root, delivered.settled,
                                settlement_height, events=events)
        report["lifecycle"] = lifecycle
        rows = [*receipt, lifecycle["funding"], *lifecycle["confirmed"]]
        expiry_height = rows[-1]["lease_expiry_height"]
    if evidence is not None:
        expiry = {"target": mine(rpc, delivered.address, expiry_height - rows[-1]["height"]), "height": expiry_height}
        report["evidence"] = export(rpc, evidence, genesis=report["chain"], checkpoint=delivered.checkpoint, rows=rows,
                                    events=events, expiry=expiry, view_out=view_out)
    return report


def zone_root(value):
    try:
        raw = bytes.fromhex(value)
    except ValueError as exc:
        raise ArgumentTypeError("Zone root must be 32 bytes of lowercase hexadecimal") from exc
    if len(raw) != 32 or raw.hex() != value:
        raise ArgumentTypeError("Zone root must be 32 bytes of lowercase hexadecimal")
    return raw


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--winner-zone-root", type=zone_root, help="commit the winner's supplied Zone root")
    parser.add_argument("--evidence", type=Path, help="write confirmed transactions, proofs and views to a new file")
    parser.add_argument("--view-out", type=Path, help="write the node view alone for a trusted fixture controller")
    parser.add_argument("--auction-wasm-manifest", type=Path, help="build OPEN, BID and SETTLE witnesses with this WASM package")
    parser.add_argument("--auction-wasm-sha256", help="independently approved SHA-256 of that manifest")
    args = parser.parse_args()
    wasm_auction = None
    if args.auction_wasm_manifest is not None or args.auction_wasm_sha256 is not None:
        if args.auction_wasm_manifest is None or args.auction_wasm_sha256 is None:
            parser.error("--auction-wasm-manifest and --auction-wasm-sha256 must be provided together")
        from namespace_project.direct_fixed_wasm import DirectAuctionWasm
        wasm_auction = DirectAuctionWasm(args.auction_wasm_manifest, args.auction_wasm_sha256)
        if wasm_auction.open_rule is None or "settle" not in wasm_auction.host.package["paths"]:
            parser.error("--auction-wasm-manifest must support OPEN, BID and SETTLE")
    if args.view_out is not None:
        if args.evidence is None or args.view_out.resolve() == args.evidence.resolve():
            parser.error("--view-out requires a separate --evidence path")
        if args.view_out.exists() or not args.view_out.parent.is_dir():
            parser.error("--view-out must name a new file in an existing directory")
    if args.evidence is not None:
        if args.winner_zone_root is None:
            parser.error("--evidence requires a --winner-zone-root")
        if args.evidence.exists() or not args.evidence.parent.is_dir():
            parser.error("--evidence must name a new file in an existing directory")
    with TemporaryDirectory(prefix="namespace-delivery-node-") as directory:
        with node(Path(directory).resolve()) as (rpc, version):
            report = exercise(rpc, version, winner_zone_root=args.winner_zone_root, evidence=args.evidence,
                              view_out=args.view_out, wasm_auction=wasm_auction)
            print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
