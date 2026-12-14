"""Build the signed #487 Lease lineage used as input to the SP1 backend."""

import argparse
from dataclasses import replace
from hashlib import sha256
import json

from check_history_input import ENGINE, SOURCE_PIN, context, replay, require, source, sponsor, statement
from fourthgraph.bsv.engine import chain_metadata
from namespace_project._fixture import _key, sign_digest
from namespace_project.direct_fixed_lease import RENEWAL_CREDITS, lease_state, prepare_lease


def signed_history():
    require(chain_metadata() == {"version": "0.14.0", "commit": ENGINE}, "expected pinned Chain-gang")
    policy, base = source("ab")
    require(sha256(b"".join(tx.serialize() for tx in base)).hexdigest() == SOURCE_PIN,
            "the authenticated #487 Path, OPEN and SETTLE sources changed")

    # Public fixture controllers 1G and 2G from the approved #487 input.
    seller, seller_public, seller_address = _key(1)
    buyer, buyer_public, buyer_address = _key(2)
    funding, previous = base[0], base[-1]
    settled = lease_state(policy, previous.outputs[0])
    require(settled.owner == seller_address, "the settled Lease has a different fixture owner")
    steps = []
    claims = []

    for depth, operation in enumerate(("update", "transfer", "renew")):
        old = lease_state(policy, previous.outputs[0])
        claims.append(statement(context(policy, "ab", base, depth), previous))
        signer, public = (buyer, buyer_public) if operation == "renew" else (seller, seller_public)
        prepared = prepare_lease(
            policy, previous.serialize(), funding.serialize(), 5 + depth, action=operation,
            owner=buyer_address if operation == "transfer" else old.owner,
            zone=sha256(b"updated").digest() if operation == "update" else old.zone,
            credits=old.credits + (RENEWAL_CREDITS if operation == "renew" else 0),
            owner_public_key=public, min_fee_sats=5_000, max_fee_sats=5_000,
        )
        signed = prepared.assemble(lambda _prev, _tx, _i, digest: sign_digest(signer, digest), sponsor)
        replay(signed, (previous, funding))
        if operation == "renew":
            replay(signed.with_script(0, b""), (previous, funding), reject=True)
            replay(replace(signed, outputs=signed.outputs[:1]), (previous, funding), reject=True)
        steps.append(signed)
        previous = signed

    claims.append(statement(context(policy, "ab", base, len(steps)), previous))
    for claim, head in zip(claims, [base[-1], *steps], strict=True):
        require(len(claim) == 100 and claim[32:68] == head.txid_wire() + bytes(4),
                "the claim must bind the actual signed Lease at output zero")
    require(steps[-1].inputs[0].outpoint() == claims[-2][32:68],
            "the RENEW input must consume the end of the preceding history")
    return base, steps, claims


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wire", action="store_true", help="include public synthetic source and signed spend bytes")
    args = parser.parse_args()
    base, steps, claims = signed_history()
    print(json.dumps({
        "namespace_profile": "namespace-history-input-test/1",
        "source_sha256": SOURCE_PIN,
        "engine": chain_metadata(),
        "native_lease_spends": {op: tx.txid() for op, tx in zip(("update", "transfer", "renew"), steps, strict=True)},
        "renew_history_statement": claims[-2].hex(),
        "next_history_statement": claims[-1].hex(),
        "native_renew_rejections": ["missing_owner_witness", "missing_payout"],
        **({"source_wire": [tx.serialize().hex() for tx in base],
            "signed_steps_wire": [tx.serialize().hex() for tx in steps]} if args.wire else {}),
    }, indent=2))


if __name__ == "__main__":
    main()
