"""Verify WASM-generated BID witnesses with Apple Container BSV verifyscript.

Reuses the approved public historical fixture. No currentness, source lineage,
new mining, public bidding window or end-to-end settlement is established.
"""
import argparse
import json
from pathlib import Path
from hashlib import sha256

from namespace_project.direct_fixed_wasm import DirectAuctionWasm
import verify_direct_fixed_bid_node as node_test


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--manifest-sha256", required=True)
    args = parser.parse_args()
    if sha256(args.manifest.read_bytes()).hexdigest() != args.manifest_sha256:
        raise ValueError("manifest differs from supplied approval")
    adapter = DirectAuctionWasm(args.manifest, args.manifest_sha256)
    node_test.prepare_bid = adapter.construct_bid
    node_test.main()


if __name__ == "__main__":
    main()
