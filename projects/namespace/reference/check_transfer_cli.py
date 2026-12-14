"""Compare unsigned CLI output with the v8 WASM-to-Script transfer receipt."""
import json
from check_sale_transport import HERE, cli, BUYER, SELLER
from offline_sale_cli import read_tx, tx


def main():
    lease = HERE / "fixtures/transfer-v8-delivery.hex"
    funding = HERE / "fixtures/transfer-v8-funding.hex"
    report = json.loads((HERE.parent / "docs/offline-transfer-five-v8.json").read_bytes())
    record = report["transfer"]
    assert read_tx(lease).txid() == record["source"] == report["buyout"]["delivery"]
    args = ["transfer", "--funding", funding, "--funding-vout", 6, "--fee-sats", 5000,
            "--recipient-hash", record["recipient"], "--public-key"]
    cli(*args, SELLER, "--lease", lease, error="owner public key")
    cli(*args, BUYER, "--lease", HERE / "fixtures/market-v7-delivery.hex", error="approved direct Lease")
    template = json.loads(cli(*args, BUYER, "--lease", lease))
    assert template["candidate_id"] == record["unsigned_id"]
    candidate = tx.Transaction.parse(bytes.fromhex(template["unsigned_tx"]))
    assert not any(i.script for i in candidate.inputs)
    assert template["credits"] == record["credits_before"] + 52500 == 157500
    assert not template["sale_shares"] and template["price_sats"] == 0
    assert [o.value for o in candidate.outputs[1:]] == record["occupancy_sats"] == [400]*5
    assert template["origin"] == report["buyout"]["origin"] == record["origin"]
    print(template["candidate_id"], "matches v8 WASM receipt")


if __name__ == "__main__":
    main()
