"""Independent v5/v7 offline actions. Only unsigned candidates leave this CLI."""
import argparse
import sys
from hashlib import new, sha256
import json
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric import ec
from ecdsa import BadSignatureError
from namespace_project.buyout import CANCEL_INTENT, prepare_cancel, prepare_listing, prepare_purchase, read_listing
from namespace_project.direct_fixed_bid import artifacts, tx
from namespace_project.direct_fixed_delivery import MAX_RAW_BYTES
from namespace_project.direct_fixed_lease import lease_state
from namespace_project.direct_fixed_source import compile_profile, load_deploy
from offline_five import verify_input, vm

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


def unpack(payload, outpoint):
    from yns_beef import decode_unconfirmed_pair
    lease, listing = decode_unconfirmed_pair(payload, tx)
    if any(len(t.serialize()) > MAX_RAW_BYTES for t in (lease, listing)):
        raise ValueError("transaction exceeds fixture limit")
    if outpoint != f"{listing.txid()}:0":
        raise ValueError("listing outpoint mismatch")
    return lease, listing


def run(args):
    profile = PROFILE.with_name("cases.market-five-v7.json") if args.market_v7 else PROFILE
    policy = compile_profile(load_deploy(profile))
    if args.beef_stdin:
        if args.lease or args.listing or not args.outpoint:
            raise ValueError("supply only --outpoint with --beef-stdin for listing materials")
        lease, listing = unpack(sys.stdin.buffer.read(2 * MAX_RAW_BYTES + 9), args.outpoint)
    else:
        if args.outpoint or not args.lease or (args.action != "list" and not args.listing):
            raise ValueError("expected local transaction files or --beef-stdin with --outpoint")
        lease = read_tx(args.lease)
        listing = None if args.action == "list" else read_tx(args.listing)
    return market(policy, args.action, lease, listing, beef_stdin=args.beef_stdin,
                  funding=read_tx(args.funding) if hasattr(args, "funding") else None,
                  candidate_check=read_tx(args.candidate) if getattr(args, "candidate", None) else None,
                  **{key:vars(args)[key] for key in ("public_key","funding_vout","fee_sats","price_sats")
                     if key in vars(args)})


def market(policy, action, lease, listing, *, beef_stdin=False, funding=None, candidate_check=None,
           public_key=None, funding_vout=None, fee_sats=None, price_sats=None):
    if action not in ("query","list","buyout","cancel","pack") or (action == "list") != (listing is None):
        raise ValueError("missing or incompatible listing")
    original = lease.outputs[0]
    old = lease_state(policy, original)
    if listing is not None:
        old, sale = read_listing(policy, lease, listing)
        if action == "pack":
            from yns_beef import encode_unconfirmed_pair
            return encode_unconfirmed_pair(lease, listing, tx)
        witness = listing.inputs[0].script
        if not witness or any(row["op"] != "PUSH" for row in artifacts.script_listing(witness)):
            raise ValueError("expected signed LIST witness")
        verify_input(listing, original, policy.lease_code, witness)

    result = dict(action=action, profile=policy.deploy_digest.hex(), chain_verified=False,
                  currentness="unknown", prefix_eligibility="fixed_fixture", seller=old.owner.hex(),
                  origin=old.round_id.hex(), credits=old.credits, listing_authorization_verified=listing is not None)
    if beef_stdin:
        result.update(transport="BEEF-v1", inclusion_verified=False, ancestry_verified=False,
                      funding_verified=False)
    if action != "query":
        public = bytes.fromhex(public_key)
        if len(public) != 33:
            raise ValueError("expected compressed public key")
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256K1(), public)
        actor = new("ripemd160", sha256(public).digest()).digest()
        index, fee = funding_vout, fee_sats
        if not 0 <= index < len(funding.outputs):
            raise ValueError("invalid funding index")
        if listing is None:
            if actor != old.owner:
                raise ValueError("expected holder key")
            candidate, sale = prepare_listing(policy, lease, price_sats, funding, index, fee)
            previous, intent = lease, sale.intent()
        elif action == "cancel":
            if actor != old.owner:
                raise ValueError("expected holder key")
            candidate = prepare_cancel(policy, lease, listing, funding, index, fee)
            previous, intent = listing, CANCEL_INTENT
        else:
            candidate = prepare_purchase(policy, lease, listing, actor, funding, index, fee)
            previous, intent = listing, b""
        raw = candidate.serialize()
        if candidate_check is not None and candidate_check.serialize() != raw:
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
    if action == "cancel":
        result.update(seller_sats=0, shares_sats=[], occupancy_sats=[], payees=[], credits_on_delivery=old.credits)
    if listing is not None:
        result["listing"] = [listing.txid(), 0]
    return result


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("list", "query", "buyout", "pack", "cancel"):
        sub = actions.add_parser(name)
        sub.add_argument("--market-v7", action="store_true", required=name == "cancel",
                         help="select the isolated cancellable v7 buyout-only lock")
        sub.set_defaults(beef_stdin=False, outpoint=None)
        if name in ("query", "buyout", "cancel"):
            sub.add_argument("--beef-stdin", action="store_true", help="read binary Lease + LIST, no proofs")
            sub.add_argument("--outpoint", help="independent LIST txid:0")
        sub.add_argument("--lease", required=name in ("list", "pack"), type=Path)
        if name == "list":
            sub.add_argument("--price-sats", type=int, required=True)
        else:
            sub.add_argument("--listing", required=name == "pack", type=Path)
        if name in ("list", "buyout", "cancel"):
            sub.add_argument("--funding", required=True, type=Path)
            sub.add_argument("--funding-vout", required=True, type=int)
            sub.add_argument("--fee-sats", required=True, type=int)
            sub.add_argument("--public-key", required=True)
            sub.add_argument("--candidate", type=Path, help="require exact match to this unsigned transaction")
    try:
        result = run(parser.parse_args(argv))
        if isinstance(result, bytes):
            sys.stdout.buffer.write(result)
        else:
            print(json.dumps(result, sort_keys=True))
    except (ValueError, OSError, vm.ScriptError, BadSignatureError) as error:
        parser.error(str(error))
