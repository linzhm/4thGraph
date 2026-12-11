"""Mine and measure a direct-pay WASM auction with 1, 8 and 32 participants."""

from argparse import ArgumentParser
from hashlib import sha256
from importlib.metadata import distribution
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from namespace_project._origin import load_fourthgraph
from namespace_project.direct_fixed_bid import tx
from namespace_project.direct_fixed_evidence import _encode, _evidence_blocks, _write_new
from namespace_project.direct_fixed_wasm import DirectAuctionWasm
from verify_direct_fixed_delivery_node import deliver_mo, zone_root
from verify_node import node

PARTICIPANTS = (1, 8, 32)
CHAIN_GANG_REVISION = "74676b9c002c452e7f21a9ed9265f4972bef03f6"
MATRIX_VIEW_SCHEMA = "fourthgraph.namespace.direct-fixed-matrix-view/1"


def funding_coinbase(rpc):
    raw_block = bytes.fromhex(rpc("getblock", rpc("getblockhash", 1), 0))
    if raw_block[80:81] != b"\x01":
        raise ValueError("expected a single funding coinbase")
    return tx.Transaction.parse(raw_block[81:])


def verify_inputs(coinbase, rows, events):
    chain_gang = load_fourthgraph("fourthgraph.bsv.chain_gang")
    parents = {coinbase.txid_wire(): (coinbase, 1)}
    for row in rows:
        transaction = tx.Transaction.parse(bytes.fromhex(events[row["operation"]]["transaction_hex"]))
        if transaction.txid() != row["txid"]:
            raise ValueError("mined transaction differs from the receipt")
        actual = [parents[item.txid] for item in transaction.inputs]
        unique = {parent.txid_wire(): parent for parent, _ in actual}
        chain_gang.validate_at_heights(transaction, unique.values(), spend_height=row["height"],
                                      activation_height=2, utxo_heights=[height for _, height in actual])
        parents[transaction.txid_wire()] = transaction, row["height"]


def write_corpus(directory, rpc, delivery, events, coinbase):
    rows = delivery.report["confirmed"]
    target = rows[-1]
    views = {"settlement": {"target": target["block"], "height": target["height"]}}
    headers, counts, blocks = _evidence_blocks(
        rpc, checkpoint=delivery.checkpoint, rows=rows, events=events, views=views,
        first_covered_height=target["height"],
    )
    view = {"schema": MATRIX_VIEW_SCHEMA, "genesis": delivery.report["chain"], "checkpoint": delivery.checkpoint,
            "root_outpoint": {"txid": rows[0]["txid"], "vout": 0}, "headers": headers,
            "transaction_counts": counts, "views": views}
    files = {
        "view.json": _encode(view),
        "events.ndjson": b"".join(_encode({"operation": row["operation"], **events[row["operation"]]}) for row in rows),
        "coverage.json": _encode(blocks),
        "funding-coinbase.hex": coinbase.serialize().hex().encode("ascii") + b"\n",
    }
    for name, raw in files.items():
        _write_new(directory / name, raw)
    return {name: {"bytes": len(raw), "sha256": sha256(raw).hexdigest()} for name, raw in files.items()}


def run_trial(directory, participants, auction, winner_zone):
    events = {}
    directory.mkdir()
    with TemporaryDirectory(prefix=f"namespace-matrix-{participants}-") as data:
        with node(Path(data).resolve()) as (rpc, version):
            delivery = deliver_mo(rpc, version, winner_zone_root=winner_zone,
                                  events=events, wasm_auction=auction, participants=participants)
            report = delivery.report
            rows = report["confirmed"]
            coinbase = funding_coinbase(rpc)
            verify_inputs(coinbase, rows, events)
            corpus = write_corpus(directory, rpc, delivery, events, coinbase)

    bids = [row for row in rows if row["operation"] == "bid" or row["operation"].startswith("bid_")]
    if len(bids) != participants - 1:
        raise ValueError("wrong number of mined bid steps for this trial")
    opening = next(row for row in rows if row["operation"] == "open")
    committed_bidders = set()
    for row in (opening, *bids):
        signed = tx.Transaction.parse(bytes.fromhex(events[row["operation"]]["transaction_hex"]))
        committed_bidders.add(signed.outputs[0].script[35:55])
    if len(committed_bidders) != participants:
        raise ValueError("trial did not contain the required distinct bidders")

    bid_bytes = sum(row["transaction_bytes"] for row in bids)
    settlement = rows[-1]
    costs = {
        "last_bid_bytes": bids[-1]["transaction_bytes"] if bids else None,
        "bid_history_raw_bytes": bid_bytes,
        "bid_history_base64_floor_bytes": 4 * ((bid_bytes + 2) // 3),
        "root_to_lease_raw_bytes": sum(row["transaction_bytes"] for row in rows),
        "settle_bytes": settlement["transaction_bytes"],
        "settle_covenant_witness_bytes": settlement["script_sig_bytes"][:2],
        "settle_funding_witness_bytes": settlement["script_sig_bytes"][2],
    }
    report.update(participants=participants, bid_steps=len(bids), corpus=corpus, costs=costs,
                  chain_gang_inputs=sum(len(row["inputs"]) for row in rows))
    _write_new(directory / "receipt.json", _encode(report))
    return report


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for corpus and receipts")
    parser.add_argument("--auction-wasm-manifest", required=True, type=Path)
    parser.add_argument("--auction-wasm-sha256", required=True, help="independently approved manifest SHA-256")
    parser.add_argument("--winner-zone-root", required=True, type=zone_root)
    args = parser.parse_args()
    auction = DirectAuctionWasm(args.auction_wasm_manifest, args.auction_wasm_sha256)
    if auction.open_rule is None or "settle" not in auction.host.package["paths"]:
        parser.error("the approved package must support OPEN, BID and SETTLE")
    source = json.loads(distribution("tx-engine").read_text("direct_url.json") or "{}")
    if source.get("vcs_info", {}).get("commit_id") != CHAIN_GANG_REVISION:
        parser.error("install the pinned chain-gang build from tools/requirements-chronicle.txt")
    args.output.mkdir()
    trials = [run_trial(args.output / str(count), count, auction, args.winner_zone_root) for count in PARTICIPANTS]
    settle_without_funder = {row["costs"]["settle_bytes"] - row["costs"]["settle_funding_witness_bytes"] for row in trials}
    if len(settle_without_funder) != 1:
        raise ValueError("settlement size changed beyond the funding witness")
    summary = {"status": "pass", "chain_gang_revision": CHAIN_GANG_REVISION,
               "settle_size_excluding_funding_witness": settle_without_funder.pop(), "trials": trials}
    raw = _encode(summary)
    _write_new(args.output / "matrix.json", raw)
    print(raw.decode("ascii"), end="")


if __name__ == "__main__":
    main()
