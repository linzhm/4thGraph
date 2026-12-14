"""Replay v7 public mock materials without keys, signing, a wallet or a node."""
import json
from check_sale_transport import HERE, SELLER, BUYER, cli
from offline_sale_cli import read_tx, tx


def main():
    directory = HERE / "fixtures"
    lease = directory / "market-v7-lease.hex"
    listing = directory / "market-v7-listing.hex"
    funding = directory / "market-v7-funding.hex"
    sale = json.loads((HERE.parent / "docs/offline-market-five-v7.json").read_bytes())["buyout"]
    point = sale["cancel_only"]["listing"] + ":0"
    assert read_tx(lease).txid() == sale["source"][0]
    packet = cli("pack", "--market-v7", "--lease", lease, "--listing", listing)
    args = ["--market-v7", "--beef-stdin", "--outpoint", point]
    query = json.loads(cli("query", *args, payload=packet))
    assert query["listing_authorization_verified"] and not query["chain_verified"]
    assert query["price_sats"] == sale["price_sats"]
    args.extend(["--funding", funding, "--fee-sats", 5000, "--funding-vout"])
    cli("cancel", *args, 1, "--public-key", BUYER, payload=packet, error="expected holder key")
    candidates = {}
    for action, index, public in (("cancel", 1, SELLER), ("buyout", 2, BUYER)):
        result = json.loads(cli(action, *args, index, "--public-key", public, payload=packet))
        assert result["currentness"] == "unknown" and not result["inclusion_verified"]
        candidate = tx.Transaction.parse(bytes.fromhex(result["unsigned_tx"]))
        assert not any(i.script for i in candidate.inputs)
        assert candidate.inputs[0].txid == read_tx(listing).txid_wire() and candidate.inputs[0].vout == 0
        if action == "cancel":
            assert candidate.outputs == (read_tx(lease).outputs[0],)
        else:
            assert [o.value for o in candidate.outputs[1:]] == [200]*5 + [11800] + [400]*5
        candidates[action] = result["candidate_id"]
    print(dict(packet_bytes=len(packet), listing=point, unsigned=candidates, chain_verified=False))


if __name__ == "__main__":
    main()
