"""Independent v5 offline actions. Only unsigned candidates leave this CLI."""
import argparse
from hashlib import new, sha256
import json
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric import ec
from ecdsa import BadSignatureError
from namespace_project.buyout import prepare_listing, prepare_purchase, read_listing
from namespace_project.direct_fixed_bid import artifacts, tx
from namespace_project.direct_fixed_delivery import MAX_RAW_BYTES
from namespace_project.direct_fixed_lease import lease_state
from namespace_project.direct_fixed_source import compile_profile, load_deploy
from offline_five import verify_input

PROFILE = Path(__file__).resolve().parents[1] / "contract/direct-fixed/cases.buyout-five-v5.json"


def read_tx(path):
    with path.open("rb") as stream:
        raw = stream.read(2 * MAX_RAW_BYTES + 3)
    if len(raw) > 2 * MAX_RAW_BYTES + 2:
        raise ValueError("transaction exceeds fixture limit")
    data = bytes.fromhex(raw.decode("ascii").strip())
    parsed = tx.Transaction.parse(data)
    if parsed.serialize() != data or not parsed.outputs:
        raise ValueError("invalid transaction encoding")
    return parsed


def run(args):
    policy = compile_profile(load_deploy(PROFILE))
    lease = read_tx(args.lease)
    original = lease.outputs[0]
    old = lease_state(policy, original)
    listing = None
    if args.action != "list":
        listing = read_tx(args.listing)
        old, sale = read_listing(policy, lease, listing)
        witness = listing.inputs[0].script
        if not witness or any(row["op"] != "PUSH" for row in artifacts.script_listing(witness)):
            raise ValueError("expected signed LIST witness")
        verify_input(listing, original, policy.lease_code, witness)

    result = dict(action=args.action, profile=policy.deploy_digest.hex(), chain_verified=False,
                  currentness="unknown", prefix_eligibility="fixed_fixture", seller=old.owner.hex(),
                  origin=old.round_id.hex(), credits=old.credits, listing_authorization_verified=listing is not None)
    if args.action != "query":
        funding = read_tx(args.funding)
        public = bytes.fromhex(args.public_key)
        if len(public) != 33:
            raise ValueError("expected compressed public key")
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256K1(), public)
        actor = new("ripemd160", sha256(public).digest()).digest()
        index, fee = args.funding_vout, args.fee_sats
        if not 0 <= index < len(funding.outputs):
            raise ValueError("invalid funding index")
        if listing is None:
            if actor != old.owner:
                raise ValueError("expected holder key")
            candidate, sale = prepare_listing(policy, lease, args.price_sats, funding, index, fee)
            previous, intent = lease, sale.intent()
        else:
            candidate = prepare_purchase(policy, lease, listing, actor, funding, index, fee)
            previous, intent = listing, b""
        raw = candidate.serialize()
        if args.candidate and read_tx(args.candidate).serialize() != raw:
            raise ValueError("candidate differs from required unsigned transaction")
        sponsor = funding.outputs[index]
        if any(op["op"] == "OP_CODESEPARATOR" for op in artifacts.script_listing(sponsor.script)):
            raise ValueError("unsupported funding script")
        def digest(i, output, code):
            return tx.hash256(tx.preimage_forkid(candidate, i, output.value, code, 0x41)).hex()
        result.update(candidate_id=sha256(raw).hexdigest(), unsigned_tx=raw.hex(),
                      previous_tx=previous.serialize().hex(), funding_tx=funding.serialize().hex(),
                      lease_input=dict(txid=previous.txid(), vout=0),
                      funding_input=dict(txid=funding.txid(), vout=index), fee_sats=fee,
                      public_key=public.hex(), intent_hex=intent.hex(), sighash=0x41,
                      digest=digest(0, previous.outputs[0], policy.lease_code),
                      funding_digest=digest(1, sponsor, sponsor.script))
    result.update(price_sats=sale.price, seller_sats=sale.net, shares_sats=sale.shares,
                  occupancy_sats=[400]*5, credits_on_delivery=sale.credits,
                  payees=[key.hex() for key in policy.prefix_payees[:5]])
    if listing is not None:
        result["listing"] = [listing.txid(), 0]
    return result


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("list", "query", "buyout"):
        sub = actions.add_parser(name)
        sub.add_argument("--lease", required=True, type=Path)
        if name == "list":
            sub.add_argument("--price-sats", type=int, required=True)
        else:
            sub.add_argument("--listing", required=True, type=Path)
        if name != "query":
            sub.add_argument("--funding", required=True, type=Path)
            sub.add_argument("--funding-vout", required=True, type=int)
            sub.add_argument("--fee-sats", required=True, type=int)
            sub.add_argument("--public-key", required=True)
            sub.add_argument("--candidate", type=Path, help="require exact match to this unsigned transaction")
    try:
        print(json.dumps(run(parser.parse_args(argv)), sort_keys=True))
    except (ValueError, OSError, BadSignatureError) as error:
        parser.error(str(error))
