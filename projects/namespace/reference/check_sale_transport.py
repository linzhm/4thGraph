"""Offline transport regression without signing or accepting unsigned LIST."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from offline_sale_cli import PROFILE, compile_profile, load_deploy, prepare_purchase, read_tx, unpack

HERE = Path(__file__).resolve().parent
LEASE = HERE / "fixtures/buyout-v5-lease.hex"
FUNDS = HERE / "fixtures/buyout-v5-funding.hex"
SELLER = "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"
BUYER = "02c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5"


def cli(*args, payload=b"", error=None):
    result = subprocess.run([sys.executable, HERE / "offline_registration.py", *map(str, args)],
                            input=payload, capture_output=True, timeout=30)
    if error:
        assert result.returncode and error in result.stderr.decode(), result.stderr
    else:
        assert not result.returncode, result.stderr
    return result.stdout


def replay(path):
    receipt = json.loads((HERE.parent / "docs/offline-buyout-five-v5.json").read_bytes())["buyout"]
    if [read_tx(LEASE).txid(), 0] != receipt["source"] or read_tx(path).txid() != receipt["listing"]:
        raise ValueError("expected the original signed v5 LIST and Lease from the receipt")
    packet = cli("pack", "--lease", LEASE, "--listing", path)
    result = json.loads(cli("buyout", "--beef-stdin", "--outpoint", receipt["listing"] + ":0",
                            "--funding", FUNDS, "--funding-vout", 1, "--fee-sats", receipt["fee_per_step"],
                            "--public-key", BUYER, payload=packet))
    expected = {key: receipt[key] for key in ("seller", "price_sats", "seller_sats", "occupancy_sats", "shares_sats")}
    expected.update(listing=[receipt["listing"], 0], credits_on_delivery=receipt["credits_after"],
                    listing_authorization_verified=True, currentness="unknown", inclusion_verified=False,
                    chain_verified=False, ancestry_verified=False, funding_verified=False)
    if any(result[key] != value for key, value in expected.items()):
        raise ValueError("unexpected BUYOUT terms or verification scope")
    print(json.dumps(dict(expected, packet_bytes=len(packet), unsigned_candidate=result["candidate_id"])))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--signed-list", type=Path, help="replay only the archived v5 LIST hex")
    options = parser.parse_args()
    if options.signed_list:
        return replay(options.signed_list)
    funds = ["--funding", FUNDS, "--fee-sats", 5000]
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "list.hex"
        template = json.loads(cli("list", "--lease", LEASE, "--price-sats", 12800,
                                  "--public-key", SELLER, *funds, "--funding-vout", 0))
        path.write_text(template["unsigned_tx"])
        point = read_tx(path).txid() + ":0"
        packet = cli("pack", "--lease", LEASE, "--listing", path)
    # No access to the sender's LIST file beyond this point.
    args = ["buyout", "--beef-stdin", *funds, "--funding-vout", 1, "--public-key", BUYER, "--outpoint"]
    cli(*args, point, payload=packet, error="expected signed LIST")
    cli(*args, point[:-1] + "1", payload=packet, error="outpoint mismatch")
    cli(*args, point, payload=packet + b"x", error="trailing bytes")
    cli(*args, point, payload=packet[:-1], error="truncated BEEF")
    # Constructor-only check. This unsigned parent has no authorized spend.
    lease, listing = unpack(packet, point)
    policy = compile_profile(load_deploy(PROFILE))
    purchase = prepare_purchase(policy, lease, listing, bytes.fromhex("06afd46bcdfd22ef94ac122aa11f241244a37ecc"),
                                read_tx(FUNDS), 1, 5000)
    assert purchase.inputs[0].txid == listing.txid_wire()
    assert [o.value for o in purchase.outputs[1:]] == [200]*5 + [11800] + [400]*5
    print(dict(packet_bytes=len(packet), unsigned_parent=point, preview_bytes=len(purchase.serialize()),
               cli_rejections=4, authorized=False, chain_verified=False))


if __name__ == "__main__":
    main()
