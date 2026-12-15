"""Isolated unsigned mo.yes and money.yes registration and holder-update rehearsal."""
import argparse
from hashlib import new, sha256
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

PROJECT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PROJECT / "resolver" / p) for p in ("python", "fourthgraph/namespace")]
from offline_auction import offer_effect, phase, inspect_entries, downstream_fixture
from build_direct_fixed import build as build_auction
from build_direct_fixed_lease import build as build_lease
from build_zone_state import build as build_zone
from namespace_project.path import PathState, compile_path, tx
from namespace_project.direct_fixed_delivery import free_output, _lease_output
from namespace_project.direct_fixed_source import compile_profile, load_deploy, GENERATOR
from namespace_project.direct_fixed_wasm import DirectAuctionWasm
from namespace_project.direct_fixed_lease import lease_state
from namespace_project.direct_fixed_lease_wasm import DirectLeaseWasm
from bsv_direct_lookup import direct_query, _open_lease_record
from bsv_zone_io import wasm_state, record_opening_value

ANCHOR = "483d133e4e4e5f83b92dedc8081cbe9aa91796cf109b58a81232bedc9ca2a289"
KEY = {"relative": "@", "kind": "A"}
FEES = dict(min_fee_sats=5000, max_fee_sats=5000)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def advance(live, candidate):
    """Spend only fixture outputs created in this rehearsal, once."""
    inputs = {(i.txid, i.vout) for i in candidate.inputs}
    require(len(inputs) == len(candidate.inputs) and inputs <= live, "missing or spent fixture input")
    live.difference_update(inputs)
    live.update((candidate.txid_wire(), i) for i in range(len(candidate.outputs)))


def register(policy, sponsor, live, anchor, label, five):
    path = compile_path(free_output(policy), five=five)
    parent = tx.Transaction((tx.Input(b"R" * 32, 0),), (path.path(PathState()),))
    require(parent.txid() == anchor, "unexpected synthetic Path root")
    index = 0
    for i, char in enumerate(label):
        previous = parent
        parent = path.candidate(parent, index, sponsor, i if i < 2 else i + 5, char)
        if five:
            from offline_five import check_path
            check_path(path, previous, index, parent, char)
        advance(live, parent)
        try:
            path.state(parent.outputs[-2]).expand(char)
        except ValueError:
            pass
        else:
            raise ValueError("duplicate character allocation")
        index = len(parent.outputs) - 1
    require(path.state(parent.outputs[index]).prefix == label.encode(), "wrong allocated path")
    require(index == 2, "no Free at this depth")
    return parent


def run(work, name, before, after, listing_floor=None, deploy=None, bid_series=False, series_rounds=None,
        opening_sats=None, sale_start=None, sale_buyout=None, sale_raises=None):
    require(name in ("mo.yes", "money.yes"), "unknown fixture")
    label, relative = direct_query(name[:-4], "A")
    demo = name == "money.yes"
    if demo:
        require(deploy and listing_floor is None and not bid_series and not series_rounds,
                "money demo requires --deploy alone")
    require(before != after, "update requires a changed A record")
    cases = load_deploy(deploy) if deploy else None
    profile = cases or json.loads((PROJECT / "contract/direct-fixed/cases.json").read_bytes())
    repeated = profile.get("deploy_version") == 9
    require(repeated == bool(sale_raises), "only v9 requires --sale-raises")
    transfer = profile.get("deploy_version") == 8 or repeated
    market = profile.get("deploy_version") == 7 or transfer
    mixed = profile.get("deploy_version") == 6 or market
    buyout_only = profile.get("deploy_version") == 5 or mixed
    if mixed:
        require(sale_start is not None and sale_buyout is not None, "mixed listing requires both prices")
    elif buyout_only:
        require(sale_buyout is not None and sale_start is None, "v5 requires buyout only")
    auction_only = profile.get("deploy_version") in (3, 4, 5, 6, 7, 8, 9)
    five = profile.get("deploy_version") == 2 or auction_only
    require(not five or demo, "five-character demo required")
    policy = compile_profile(profile)
    preview = sale_start is not None or sale_buyout is not None
    require(not preview or policy.variable_open, "listing preview requires v4")
    anchor = ANCHOR
    if cases:
        path = compile_path(free_output(policy), five=five)
        anchor = tx.Transaction((tx.Input(b"R" * 32, 0),), (path.path(PathState()),)).txid()
    require(opening_sats is None or policy.variable_open, "custom OPEN requires v4")
    initial_quote = policy.price_floor if opening_sats is None else opening_sats
    require(type(initial_quote) is int and initial_quote >= 1, "expected a positive opening quote")
    quote = initial_quote + (initial_quote + 15) // 16
    amounts = (30000, 30000, initial_quote + 5000, 5000, 5000)
    if listing_floor is not None or demo:
        amounts += (quote + 5000, 7000)
    if demo:
        amounts += (30000, 30000, 30000, 5000)
    sponsor = tx.Transaction((tx.Input(b"S" * 32, 0),),
                             tuple(tx.Output(n, b"\x51") for n in amounts))
    live = {(bytes.fromhex(anchor)[::-1], 0)}
    live.update((sponsor.txid_wire(), i) for i in range(len(sponsor.outputs)))
    free = register(policy, sponsor, live, anchor, label, five)
    try:
        register(policy, sponsor, live, anchor, label, five)
    except ValueError as exc:
        require(str(exc) == "missing or spent fixture input", "unexpected duplicate error")
    else:
        raise ValueError("root spent twice")

    def adapter(builder, kind, directory):
        package = work / directory
        digest = builder(PROJECT.parents[1], package, deploy=cases)["package"]["sha256"]
        return kind(package / "manifest.json", digest)

    auction = adapter(build_auction, DirectAuctionWasm, "auction")
    holder = adapter(build_lease, DirectLeaseWasm, "lease")
    manifest = build_zone(work / "zone")
    zone = SimpleNamespace(manifest=Path(manifest["file"]), manifest_sha256=manifest["sha256"])

    def commit(address):
        records = [{"key": KEY, "value": str(address)}]
        root = wasm_state(zone, "zone_root", records=records)["zone"]
        def proof(key):
            return wasm_state(zone, "prove_zone_record", records=records, key=key)
        return bytes.fromhex(root), proof(KEY), (proof({"relative": "@", "kind": "YNSOFFLINE"}), None)

    def resolve(head, opening):
        state = lease_state(policy, head.outputs[0])
        result = _open_lease_record(zone, state.zone.hex(), relative, "A", *opening)
        require(result["status"] == "current", "unverified opening")
        return record_opening_value(result["record"])

    owner = new("ripemd160", sha256(GENERATOR).digest()).digest()
    root, *initial = commit(before)
    competing = listing_floor is not None or demo
    opener = b"\x11" * 20 if competing else owner
    h_bid = 107 + policy.bid_blocks
    h_settle = (h_bid if competing else 107) + policy.bid_blocks + 1
    if not competing and not cases:
        h_settle = 114  # Original fixed-gate smoke fixture.
    opening = auction.construct_open(policy, free.serialize(), 0, sponsor.serialize(), 2,
                                     bidder=opener, zone=bytes(32) if competing else root,
                                     gate_height=h_settle, opening_sats=initial_quote, **FEES)
    available = live.copy()
    latest = opening.transaction
    advance(live, latest)
    extra = {}
    if bid_series or series_rounds:
        require(cases and competing, "series requires --deploy and --listing-floor")
        from offline_auction import bid_series as series
        extra["series"] = {mode: series(policy, auction, opening, opener, FEES, mode == "fresh", series_rounds or 64)
                           for mode in ("repeat", "fresh")}
    if competing:
        # The offline fixture chooses the last eligible BID block.
        require(phase(107, h_bid, policy.bid_blocks) == "bid", "closed")
        bid = auction.construct_bid(policy, latest.serialize(), sponsor.serialize(), 5,
                                    opening.opening_table, bidder=owner, zone=root, quote=quote,
                                    prefix_payees=policy.prefix_payees, **FEES)
        latest = bid.transaction
        advance(live, latest)
        require(phase(h_bid, h_settle, policy.bid_blocks) == "settle", "not due")
        extra["issuance"] = dict(open_sats=initial_quote, bid_sats=quote,
                                 compensation_sats=latest.outputs[2].value, winner=owner.hex(),
                                 assumed_heights=[107, h_bid, h_settle], cutoff_enforced=False)
    settlement = auction.construct_settle(policy, latest.serialize(), sponsor.serialize(), 3, **FEES)
    lease = settlement.transaction
    advance(live, lease)
    if auction_only:
        from offline_five import check_auction_only
        check_auction_only(policy, auction, free, sponsor, opening, bid, settlement, owner, root)
        extra["issuance"].update(reserve_sats=profile["reserve_sats"], first_term_occupancy_sats=0,
                                 free=[free.txid(), 0], opening=opening.transaction.txid(),
                                 bid=latest.txid(), settlement=lease.txid(), direct_claim_rejected=True,
                                 covenant_inputs_verified=5, short_free_outputs=0)
    elif demo:
        paid = lease_state(policy, lease.outputs[0])
        require(paid.owner == owner and resolve(lease, initial) == str(before), "auction delivery failed")
        source = opening.transaction.inputs[0]
        if five:
            from offline_five import claim, verify_input
            verify_input(opening.transaction, free.outputs[0], policy.auction_code, opening.covenant_script_sigs[0])
            model, status = claim(policy, auction, free, sponsor, owner, root, 5000,
                                  (opening.transaction, latest, lease))
            rejection = {"status": status}
        else:
            # Historical v1 has no zero-price route.
            round_id = sha256(b"offline-free-model/v1" + source.outpoint()).digest()
            model = tx.Transaction((source, tx.Input(sponsor.txid_wire(), 10)),
                                   (_lease_output(policy, round_id + owner + root),))
            request = auction.request(free.serialize(), sponsor.serialize(), model, 0, None, 5000, 5000, path="open")
            rejection = auction.host.call("prepare_spend", request)
            require(rejection.get("status") == "InvalidSuccessor", "unexpected free OPEN")
        advance(available, model)
        for view, other in ((live, model), (available, opening.transaction)):
            require((source.txid, source.vout) not in view and
                    (other.inputs[1].txid, other.inputs[1].vout) in view, "wrong conflict")
            try:
                advance(view.copy(), other)
            except ValueError as exc:
                require(str(exc) == "missing or spent fixture input", "unrelated conflict")
            else:
                raise ValueError("accepted competing allocation")
        extra["free_model"] = dict(free=[free.txid(), 0], paid_open=opening.transaction.txid(),
                                   paid_settle=lease.txid(), paid_resolved=resolve(lease, initial),
                                   model_lease=model.txid(), registration_sats=0, occupancy_sats=0,
                                   wasm_status=rejection["status"], detail=rejection.get("detail"),
                                   executable=False, conflict_both_orders=True, short_free_outputs=0 if five else 4)
        paid_live, paid_lease = live, lease
        live, lease = available, model
    old = lease_state(policy, lease.outputs[0])
    if cases:
        require(old.credits == policy.term_blocks, "compiled Lease term mismatch")
    if cases and not demo:
        term, charge = offer_effect("public_first", term=policy.term_blocks, fee=cases["occupancy_sats"],
                                     valid=True, funded=cases["occupancy_sats"])
        share, pending = divmod(charge, 2)
        extra["deployment"] = dict(profile_sha256=policy.deploy_digest.hex(), version=cases["deploy_version"],
                                   test_only=cases.get("test_only", False),
                                   required_public_first=dict(blocks=term, occupancy_sats=charge),
                                   lease_credits=old.credits, assumed_expiry=h_settle + old.credits,
                                   assumed_grace_end=h_settle + old.credits + policy.grace_blocks,
                                   occupancy_preview={"root": share + pending, "m": share, "unassigned": 0},
                                   secondary_platform_bps=cases["secondary_platform_bps"], payments_applied=False)
    require(old.owner == owner and resolve(lease, initial) == str(before), "initial resolution failed")
    controller = GENERATOR
    if buyout_only:
        if mixed:
            from offline_mixed import exercise_mixed
            purchased, controller, sale = exercise_mixed(policy, lease, sale_start, sale_buyout, live, advance, market=market, raises=sale_raises)
        else:
            from offline_buyout import exercise_buyout
            funding, listing, purchased, controller, sale = exercise_buyout(policy, lease, sale_buyout)
            live.update((funding.txid_wire(), i) for i in range(2))
            advance(live, listing)
            advance(live, purchased)
        lease = purchased
        old = lease_state(policy, purchased.outputs[0])
        owner = old.owner
        require((bytes.fromhex(sale["listing"])[::-1], 0) not in live, "listing still spendable")
        require(resolve(purchased, initial) == str(before), "buyer Zone mismatch")
        sale["resolved"] = str(before)
        extra["buyout"] = sale
    updated, *replacement = commit(after)
    def update_and_check(lease, old, live, actor=2):
        def prepare(public_key):
            prepared = holder.prepare_lease(policy, lease.serialize(), sponsor.serialize(), 4, action="update",
                                        owner=old.owner, owner_public_key=public_key, zone=updated,
                                        credits=old.credits, **FEES)
            if buyout_only:
                from namespace_project._fixture import _key, sign_digest
                from offline_five import verify_input
                # The WASM assembler expects a nonempty funding field. Drop its
                # placeholder before checking the synthetic OP_TRUE-funded spend.
                signed = prepared.assemble(lambda *args: sign_digest(_key(actor)[0], args[-1]),
                                           lambda *args: b"\x00").with_script(1, b"")
                verify_input(signed, lease.outputs[0], policy.lease_code, signed.inputs[0].script)
                return signed
            return prepared.transaction

        public = controller
        rejected_key = GENERATOR if buyout_only else b"\x03" + GENERATOR[1:]
        if actor == 4:
            from namespace_project._fixture import _key
            public, rejected_key = _key(actor)[1], controller
        try:
            prepare(rejected_key)
        except ValueError as exc:
            require("owner public key" in str(exc), "unexpected owner rejection")
        else:
            raise ValueError("wrong holder accepted")
        change = prepare(public)
        advance(live, change)
        current = lease_state(policy, change.outputs[0])
        require((change.inputs[0].txid, change.inputs[0].vout) == (lease.txid_wire(), 0)
                and (current.owner, current.round_id, current.credits) == (old.owner, old.round_id, old.credits),
                "update changed holder or lineage")
        require(resolve(change, replacement) == str(after), "updated record rejected")
        try:
            resolve(change, initial)
        except ValueError:
            pass
        else:
            raise ValueError("previous record accepted under updated root")
        return change, current

    if transfer:
        from offline_transfer import exercise
        branch = live.copy()
        moved, transferred_state, record = exercise(policy, holder, lease, sponsor, branch, advance)
        change_by_recipient, _ = update_and_check(moved, transferred_state, branch, actor=4)
        record.update(recipient_update=change_by_recipient.txid(), resolved=resolve(change_by_recipient, replacement))
        extra["transfer"] = record
    change, current = update_and_check(lease, old, live)
    if preview and not buyout_only:
        from offline_auction import listing_preview
        extra["listing_preview"] = listing_preview(policy, change, live, GENERATOR, sale_start, sale_buyout)
    if demo and not auction_only:
        paid_change, _ = update_and_check(paid_lease, paid, paid_live)
        extra["issuance"].update(update=paid_change.txid(), resolved_after=resolve(paid_change, replacement),
                                 first_offer_occupancy_required=cases["occupancy_sats"],
                                 first_offer_occupancy_applied=False)
    if buyout_only:
        extra["buyout"].update(buyer_update=change.txid(), buyer_resolved=resolve(change, replacement),
                               seller_update_rejected=True, listing_consumed=True, buyer_update_verified=True)
    elif demo:
        renewal = holder.prepare_lease(policy, change.serialize(), sponsor.serialize(), 6,
                                       action="renew", owner=owner, owner_public_key=GENERATOR, zone=updated,
                                       credits=current.credits + policy.renewal_credits, **FEES).transaction
        successor = lease_state(policy, renewal.outputs[0])
        require(successor.credits == 2 * policy.term_blocks, "renewal mismatch")
        receipt = extra["issuance" if auction_only else "free_model"]
        receipt.update(update=change.txid(), credits=current.credits,
                                   renewal_credits=successor.credits, renewal_sats=renewal.outputs[1].value,
                                   atomic_transfer_renewal=False, profile=policy.deploy_digest.hex())
        if five and not auction_only:
            receipt = extra.pop("free_model")
            receipt["lease"] = receipt.pop("model_lease")
            receipt.update(script_verified=True, funding_signed=False, path_depth=5,
                           owner=owner.hex(), origin=old.round_id.hex(), miner_fee_sats=5000,
                           paid_open_script_verified=True, non_free_rejected=True,
                           short_free_rejected=True, changed_child_rejected=True)
            extra["free_claim"] = receipt
    elif competing:
        extra["lease_entries"] = inspect_entries(policy, holder, change, live, sponsor,
                                                 GENERATOR, listing_floor, FEES, h_settle)
        buyer = b"\x44" * 20
        for mode in ("public", "holder"):
            terms = extra["lease_entries"][mode]
            delivered, result = downstream_fixture(policy, auction, change, terms, buyer, root, FEES)
            result["resolved"] = resolve(delivered, initial)
            require(result["resolved"] == str(before), "buyer resolution failed")
            terms["conditional"] = result
    return dict(**extra, scope="unsigned_offline_fixture", name=name, root=anchor, before=str(before), after=str(after),
                initial_zone=old.zone.hex(), updated_zone=current.zone.hex(), stale_rejected=True,
                duplicate_rejected=True, wrong_key_rejected=True, holder_authorized=False, chain_verified=False)


if __name__ == "__main__":
    if sys.argv[1:] == ["app","fixture-prefix-pair","money."]:
        from check_named_header_sale import run
        raise SystemExit(run(prefix_pair=True))
    if sys.argv[1:] == ["app","fixture-header-sale","money."]:
        from check_named_header_sale import run
        raise SystemExit(run())
    if sys.argv[1:2] == ["app"]:
        from namespace_app import main
        raise SystemExit(main(sys.argv[2:]))
    if sys.argv[1:2] == ["claim-proof"]:
        from claim_profiles import main
        raise SystemExit(main(sys.argv[2:]))
    if sys.argv[1:2] == ["inspect-lease"]:
        from offline_claim import inspect_lease
        inspect_lease(sys.argv[2:])
        raise SystemExit
    if sys.argv[1:2] == ["claim"]:
        from offline_claim import main
        main(sys.argv[2:])
        raise SystemExit
    if sys.argv[1:2] == ["transfer"]:
        from offline_transfer import main
        main(sys.argv[2:])
        raise SystemExit
    if sys.argv[1:2] in (["path-init"], ["path-expand"], ["path-query"], ["path-open"]):
        from offline_path_cli import main
        main(sys.argv[1:])
        raise SystemExit
    if sys.argv[1:2] in (["list"], ["query"], ["buyout"], ["pack"], ["cancel"]):
        from offline_sale_cli import main
        main(sys.argv[1:])
        raise SystemExit
    parser = argparse.ArgumentParser(description=__doc__, epilog="Namespace backend: app. Proof diagnostics: claim-proof. Direct: transfer (v8), inspect-lease and claim (v10 fixture). Path: path-init, path-expand, path-query, path-open. Independent v5/v7 actions: list, pack, query, buyout, cancel (v7 only) (use ACTION --help)")
    parser.add_argument("--series-rounds", type=int, choices=(128, 256))
    parser.add_argument("--bid-series", action="store_true")
    parser.add_argument("--sale-raises", nargs="+", type=int, help="v9 secondary quotes after first BID")
    parser.add_argument("--sale-start", type=int, help="v4 preview or v6 first bid in satoshis")
    parser.add_argument("--sale-buyout", type=int, help="v4 preview or v5/v6/v7/v8 fixture buyout in satoshis")
    parser.add_argument("--opening-sats", type=int, help="v4 first bid in satoshis")
    parser.add_argument("--deploy", type=Path, help="versioned offline cases JSON for a fresh deployment")
    parser.add_argument("--listing-floor", type=int, help="exercise BID and preview separate Lease entry terms")
    parser.add_argument("name", choices=["mo.yes", "money.yes"])
    parser.add_argument("before", type=IPv4Address)
    parser.add_argument("after", type=IPv4Address)
    os.environ.update(CARGO_NET_OFFLINE="true", GOPROXY="off", GOTOOLCHAIN="local")
    with TemporaryDirectory() as tmp:
        print(json.dumps(run(Path(tmp), **vars(parser.parse_args())), sort_keys=True))
