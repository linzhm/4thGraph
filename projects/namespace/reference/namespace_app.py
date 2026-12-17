"""Offline Namespace application boundary. Call execute with parsed transactions, never keys for signing."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ecdsa import BadSignatureError
from claim_lineage import BASE, rules
from namespace_project.direct_fixed_bid import prepare_bid, tx
from namespace_project.direct_fixed_delivery import MAX_RAW_BYTES, prepare_settle
from namespace_project.direct_fixed_lease import lease_state, prepare_lease
from namespace_project.direct_fixed_source import compile_profile, load_deploy
from namespace_project.single_claim import identity
from offline_five import vm
from offline_path_cli import run as path_run
from offline_sale_cli import market, read_tx, unpack
from offline_transfer import prepare as transfer


def _policy(version):
    return compile_profile(load_deploy(BASE / f"cases.{version}.json"))


def _path(action, *, name=None, history=b"", bidder=None, zone=None, quote=None, gate=None, opening=None):
    op = {"root":"init", "prefix":"query", "lookup":"query", "resolve":"query"}.get(action, action)
    if action != "root" and not isinstance(name, str):
        raise ValueError("expected a name")
    if action in ("lookup","resolve") and not name.endswith("."):
        raise ValueError("expected terminal with final dot")
    if action in ("prefix","expand") and name.endswith("."):
        raise ValueError("expected a public prefix without final dot")
    args = SimpleNamespace(action="path-"+op, v9=True, name=name, bidder=bidder, zone=zone, quote=quote, gate=gate)
    raw = path_run(args, data=history, structured=True)
    if op == "init":
        return dict(history=raw, root=tx.Transaction.parse(bytes.fromhex(raw)).txid(), status="preview")
    if op != "query":
        return dict(raw, status="preview", funding="synthetic")
    result = json.loads(raw)
    if result["outpoint"] is None:
        return dict(result, status="absent_in_history")
    return _resolve(action, result, opening)


def _resolve(action, result, opening):
    if action != "resolve":
        return dict(result, status="history_unverified")
    if result["role"] != "lease" or not opening:
        return dict(result, status="unavailable", reason="lease_and_zone_openings_required")
    from build_zone_state import build
    from bsv_direct_lookup import _open_lease_record
    from bsv_zone_io import record_opening_value
    with TemporaryDirectory() as tmp:
        package = build(Path(tmp)/"zone")
        zone_config = SimpleNamespace(manifest=Path(package["file"]), manifest_sha256=package["sha256"])
        record = _open_lease_record(zone_config, result["zone"], "@", "A", opening["record"],
                                    (opening["offline_guard"], None))
    if record["status"] != "current":
        return dict(result, status="unavailable", reason=record["status"])
    return dict(result, status="history_unverified", verified_zone_value=record_opening_value(record["record"]))


def _sale(action, *, lease=None, listing=None, beef=None, outpoint=None, funding=None,
          funding_vout=None, public_key=None, fee_sats=None, price_sats=None):
    if beef is not None:
        if lease or listing or action == "list" or not outpoint:
            raise ValueError("expected BEEF and independent LIST outpoint")
        lease, listing = unpack(beef, outpoint)
    elif outpoint or action == "import-beef" or lease is None:
        raise ValueError("expected local parents or BEEF with outpoint")
    if action not in ("query","import-beef") and any(
            x is None for x in (funding, funding_vout, public_key, fee_sats)):
        raise ValueError("missing funding or signer material")
    result = market(_policy("market-five-v7"), "query" if action=="import-beef" else action,
                    lease, listing, beef_stdin=beef is not None, funding=funding,
                    funding_vout=funding_vout, public_key=public_key, fee_sats=fee_sats, price_sats=price_sats)
    if action == "import-beef":
        result.update(lease_tx=lease.serialize().hex(), listing_tx=listing.serialize().hex())
    return dict(result, status="preview" if "unsigned_tx" in result else "history_unverified")


def _spend(policy, action, *, previous, funding, funding_vout, fee_sats, public_key=None, recipient_hash=None,
           zone=None, bidder=None, quote=None, table=None):
    owner_action = action in ("transfer","renew","zone")
    args = (policy, previous.serialize(), funding.serialize(), funding_vout)
    fees = dict(min_fee_sats=fee_sats, max_fee_sats=fee_sats)
    if action == "transfer":
        prepared = transfer(prepare_lease, policy, previous, funding, funding_vout, bytes.fromhex(public_key),
                            bytes.fromhex(recipient_hash), fee_sats)
    elif owner_action:
        old = lease_state(policy, previous.outputs[0])
        prepared = prepare_lease(*args, action="renew" if action=="renew" else "update",
                                 owner_public_key=bytes.fromhex(public_key), owner=old.owner,
                                 zone=bytes.fromhex(zone) if action=="zone" else old.zone,
                                 credits=old.credits+(policy.renewal_credits if action=="renew" else 0), **fees)
    elif action == "bid":
        prepared = prepare_bid(*args, bytes.fromhex(table), bidder=bytes.fromhex(bidder),
                               zone=bytes.fromhex(zone), quote=quote, prefix_payees=policy.prefix_payees, **fees)
    else:
        prepared = prepare_settle(*args, **fees)
    raw = prepared.transaction.serialize()
    result = dict(status="preview", unsigned_tx=raw.hex(), candidate_id=sha256(raw).hexdigest(),
                  funding_digest=prepared.funding_digest.hex(), fee_sats=prepared.fee_sats, sighash=65,
                  previous_tx=args[1].hex(), funding_tx=args[2].hex(), profile=policy.deploy_digest.hex(),
                  output_sats=[o.value for o in prepared.transaction.outputs])
    if owner_action:
        result.update(digest=prepared.owner_digest.hex(), intent_hex=prepared._intent[:-33].hex(),
                      public_key=public_key, credits=lease_state(policy, prepared.transaction.outputs[0]).credits)
    else:
        result.update(covenant_script_sigs=[w.hex() for w in prepared.covenant_script_sigs],
                      time_eligibility="unknown")
        if action == "bid":
            result["successor_table"] = prepared.successor_table.hex()
    return result


def _shares(action, *, name, sources, lease=None, selected=None):
    if name != "money.":
        return dict(status="unavailable", reason="unsupported_fixture_terminal")
    policies, _ = rules(batch=True)
    lock = policies["moneygod"].locked_share
    points = {f"{t.txid()}:{i}":o.value for t in sources for i,o in enumerate(t.outputs)
              if o.script == lock and o.value == 100}
    if action == "shares":
        return dict(status="history_unverified" if points else "absent_in_history", shares=points)
    if lease is None or not selected or len(selected)!=2 or len(set(selected))!=2 or not set(selected)<=points.keys():
        raise ValueError("expected one Lease and two distinct selected matching shares")
    state = lease_state(policies["money"], lease.outputs[0])
    if identity(lease.outputs[0])[1] != name.encode():
        raise ValueError("different terminal")
    from claim_abi import require_native
    try:
        require_native(policies["money"].lease_code, lock)
    except NotImplementedError:
        reason = "native_verifier_unavailable"
    else:
        reason = "proof_bearing_claim_path_unavailable"
    return dict(status="unavailable", reason=reason, selected=selected,
                owner=state.owner.hex(), lease=[lease.txid(),0], currentness="unknown")


def _named(action, *, history=b"", name=None, bidder=None, zone=None, quote=None, public_key=None,
           recipient_hash=None, opening=None, selected=None):
    """One offline graph. Only witnessed predecessors advance the supplied history."""
    from claim_lineage import CHILD, TARGET, GATES, _heads, named_bid, parse_history
    from namespace_project.path import PathState
    from namespace_project.single_claim import edge
    from namespace_project.direct_fixed_bid import _pair_state
    from namespace_project.direct_fixed_delivery import prepare_open, prepare_settle
    from namespace_project.direct_fixed_lease import RENEWAL_PRICE
    from offline_path_cli import checked_edge
    from offline_path_terminal import opening as open_pair, sponsor, witnessed, FEES

    policies, path = rules(batch=True)
    root = tx.Transaction((tx.Input(b"R"*32,0),), (path.path(PathState()),))
    pin = json.loads((BASE.parents[1]/"reference/fixtures/claim-v11/settle.json").read_bytes())
    if pin["root"] != [root.txid(),0] or pin["domain"] != policies[TARGET].domain.hex():
        raise ValueError("unrecognized named deployment")
    common = dict(root=root.txid(), deployment="isolated-two-share-v11", time_eligibility="unknown")

    def unavailable(reason):
        return dict(common, status="unavailable", reason=reason)

    if action in ("query","list","buyout","cancel","import-beef"):
        return unavailable("unsupported_v11_market_path")
    if action == "root":
        if history:
            raise ValueError("root initialization does not import history")
        return dict(common, status="preview", history=root.serialize().hex())
    rows = parse_history(history)
    controls, heads, tables = _heads(rows, policies, path, application=True)
    label = name.removesuffix(".")
    if not label or not CHILD.startswith(label):
        return unavailable("unsupported_v11_path")
    if action in ("prefix","expand"):
        if label != name:
            raise ValueError("expected a public control")
    elif name != label+"." or label not in policies:
        return unavailable("unsupported_v11_terminal")
    plan = []

    def append(kind, raw):
        plan.append(dict(action=kind, txid=raw.txid(), inputs=[[i.txid[::-1].hex(),i.vout] for i in raw.inputs],
                         line=len(rows)+1))
        rows.append(raw)

    def preview():
        encoded = "\n".join(t.serialize().hex() for t in rows)
        if len(encoded)+1 > 8388608 or len(rows)>64:
            raise ValueError("offline history limit")
        return dict(common, history=encoded, plan=plan, status="preview", funding="synthetic")

    if action in ("expand","open"):
        for n in range(1,len(label)+1):
            prefix = label[:n]
            if prefix in controls:
                continue
            parent, slot = controls[prefix[:-1]]
            raw = checked_edge(edge(path, policies, prefix), parent, slot, prefix[-1])
            append("EXPAND",raw)
            controls[prefix] = (raw,len(raw.outputs)-1)
            if prefix in policies:
                heads[prefix] = ("free",raw)
        if action == "expand":
            return preview()
    if action == "prefix":
        if label not in controls:
            return dict(common, status="absent_in_history")
        parent, slot = controls[label]
        return dict(common, status="history_unverified", role="control", outpoint=[parent.txid(),slot])
    if action == "shares":
        return dict(common, **_shares(action, name=name, sources=rows))
    if label not in heads:
        return dict(common, status="absent_in_history") if action=="lookup" else unavailable("missing_predecessor")
    role, previous = heads[label]
    policy = policies[label]
    if action in ("lookup","resolve"):
        result = dict(common, role=role, name=name, outpoint=[previous.txid(),0])
        if role == "opened":
            state, amount, gate = _pair_state(previous, policy)
            result.update(leader=state[33:53].hex(), quote_sats=amount, gate=gate)
        if role == "lease":
            state = lease_state(policy,previous.outputs[0])
            result.update(owner=state.owner.hex(), zone=state.zone.hex(), origin=state.round_id.hex(),
                          credits=state.credits, domain=policy.domain.hex())
        return _resolve(action,result,opening)
    if action == "open":
        if role != "free":
            return unavailable("terminal_already_allocated")
        if policy.locked_share and quote != 6400:
            return unavailable("locked_share_open_requires_6400")
        raw = open_pair(policy,previous,prepare_open,bytes.fromhex(bidder),bytes.fromhex(zone),quote,GATES[label])
        append("OPEN",raw)
        return preview()
    if action in ("bid","settle"):
        if role != "opened":
            return unavailable("missing_current_pair")
        if action == "bid":
            raw, _ = named_bid(policy,previous,tables[label],bytes.fromhex(bidder),bytes.fromhex(zone),quote)
        else:
            prep = prepare_settle(policy,previous.serialize(),sponsor(previous,0).serialize(),0,**FEES)
            raw = witnessed(policy,previous,prep)
        append(action.upper(),raw)
        return preview()
    if role != "lease":
        return unavailable("missing_current_lease")
    if action == "claim":
        if label != TARGET:
            return unavailable("unsupported_share_target")
        points = _shares("shares",name=name,sources=rows)["shares"]
        if not selected or len(set(selected))!=len(selected) or not set(selected)<=points.keys():
            raise ValueError("select distinct matching historical shares")
        return dict(unavailable("native_verifier_unavailable"), selected=selected, required_shares=2,
                    selection_complete=len(selected)==2)
    if action not in ("zone","transfer","renew"):
        return unavailable("unsupported_v11_action")
    cost = {"zone":0, "transfer":policy.transfer_occupancy, "renew":RENEWAL_PRICE}[action]
    prepared = _spend(policy,action,previous=previous,funding=sponsor(previous,cost),funding_vout=0,
                      fee_sats=5000,public_key=public_key,recipient_hash=recipient_hash,zone=zone)
    return dict(common, **prepared, funding="synthetic")


def _amounts():
    """Read the bundled v9 examples only. Branch totals are alternatives."""
    receipt = BASE.parents[1] / "docs/offline-raises-five-v9.json"
    data = json.loads(receipt.read_bytes())
    first, sale, direct = (data[key] for key in ("issuance", "buyout", "transfer"))
    shares = sale["shares_at_settle"]
    topups = sale["topups"]
    if len(shares) != 5 or len(topups) != 5 or any(
            type(x) is not int or x < 0 for x in shares + topups):
        raise ValueError("expected five fixed root and prefix slots")
    if (sale["seller_at_settle"] + sum(shares) != sale["compensation"]
            or sale["seller_total"] + sum(shares) + sum(topups) != sale["price_sats"]
            or direct["price_sats"] != 0 or direct["sale_shares"]):
        raise ValueError("inconsistent v9 archive amounts")
    return dict(status="archive_only", source=receipt.name, name=data["name"],
                overlay_fee_sats=None, overlay_pricing="separate_unquoted",
                issuance={k: first[k] for k in ("reserve_sats", "first_term_occupancy_sats",
                                                "open_sats", "bid_sats")},
                prefix_eligibility=sale["prefix_eligibility"],
                listing_materials=dict(
                    status="references_only", lease_outpoint=sale["source"],
                    listing_outpoint=[sale["listing"], 0],
                    listing_consumed_in_fixture=sale["listing_consumed"],
                    buyout_input_outpoint=sale["spent_high"],
                    input_lock_hex=None, input_value_sats=None,
                    beef_in_receipt=False, buyout_ready=False,
                    missing_from_receipt=["lease_tx", "listing_tx", "bid_chain_raw"],
                    note="Historical mixed sale. Read lock and value from the selected BID output. "
                         "A Lease/LIST BEEF pair alone omits subsequent bids."),
                occupancy_at_bid_sats=sale["occupancy_at_bid"],
                alternative_outcomes={
                    "auction": dict(price_sats=sale["compensation"],
                                    seller_sats=sale["seller_at_settle"],
                                    root_and_prefix_total_sats=sum(shares)),
                    "buyout": dict(price_sats=sale["price_sats"], seller_sats=sale["seller_total"],
                                   root_and_prefix_total_sats=sum(shares) + sum(topups),
                                   root_and_prefix_topup_sats=sum(topups),
                                   occupancy_at_buyout_sats=sale["occupancy_at_buyout"])},
                direct_transfer=dict(price_sats=direct["price_sats"],
                                     sale_shares_sats=sum(direct["sale_shares"]),
                                     occupancy_sats=sum(direct["occupancy_sats"])))


def _release(name, height, deploy, **schedule):
    """Local schedule only. Never authorize OPEN or alter the deployment digest."""
    from bsv_zone_io import LABEL

    label = name.removesuffix(".")
    if not name.endswith(".") or not LABEL.fullmatch(label):
        raise ValueError("expected canonical terminal name such as money.")
    if any(type(n) is not int or not 0 <= n <= 0xffffffff
           for n in [height, *schedule.values()] if n is not None) or height is None:
        raise ValueError("expected unsigned block heights")
    profile = load_deploy(deploy)
    if "auction_min_chars" not in profile:
        raise ValueError("expected an auction deployment")
    tier = "5plus" if len(label) >= 5 else ("1_2" if len(label) <= 2 else str(len(label)))
    start = schedule.get("at_" + tier)
    status = "unconfigured" if start is None else (
        "before_threshold" if height < start else "threshold_reached")
    result = dict(name=name, status=status, test_height=height, release_height=start,
                  deploy_version=profile["deploy_version"], contract_enforced=False,
                  meets_profile_min_chars=len(label) >= profile["auction_min_chars"])
    if result["meets_profile_min_chars"]:
        result.update(reserve_sats=profile["reserve_sats"],
                      first_term_occupancy_sats=profile["first_term_occupancy_sats"],
                      minimum_bid_sats=profile["price_floor"],
                      subsequent_term_occupancy_sats=profile["occupancy_sats"],
                      overlay_pricing="separate_unquoted")
    return result


def execute(action, *, v11=False, **materials):
    """One in-process entry for CLI and applications. No policy or proof override."""
    if v11:
        result = _named(action, **materials)
    elif action == "amounts":
        result = _amounts()
    elif action == "release":
        result = _release(**materials)
    elif action in ("root","prefix","lookup","resolve","expand","open"):
        result = _path(action, **materials)
    elif action in ("query","import-beef","list","buyout","cancel"):
        result = _sale(action, **materials)
    elif action in ("bid","settle","transfer","renew","zone"):
        policy = _policy("raises-five-v9" if action in ("bid","settle") else "transfer-five-v8")
        result = _spend(policy, action, **materials)
    elif action in ("shares","claim"):
        result = _shares(action, **materials)
    else:
        raise ValueError("unsupported application operation")
    return dict(result, action=action, chain_verified=False, currentness="unknown", scope="offline_fixture")


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--v11",action="store_true",help="use only the isolated named graph (before action)")
    named = bool(argv) and argv[0] == "--v11"
    actions = parser.add_subparsers(dest="action", required=True)
    if not named:
        actions.add_parser("amounts", help="historical v9 example amounts only")
        release = actions.add_parser("release", allow_abbrev=False,
                                     help="compare explicit test heights only, no chain eligibility")
        release.add_argument("name")
        release.add_argument("--deploy", type=Path, required=True)
        release.add_argument("--height", type=int, required=True)
        for tier in ("5plus", "4", "3", "1-2"):
            release.add_argument("--at-" + tier, type=int,
                                 help="absolute test height for " + tier)
    for op in ("root","prefix","lookup","resolve","expand","open","query","import-beef","list","buyout",
               "cancel","bid","settle","transfer","renew","zone","shares","claim"):
        sub = actions.add_parser(op, allow_abbrev=False)
        if named:
            if op in ("root","query","list","buyout","cancel","import-beef"):
                continue
            sub.add_argument("name")
            sub.add_argument("--history", required=True, type=Path)
            if op in ("open","bid"):
                sub.add_argument("--bidder",required=True)
                sub.add_argument("--quote",type=int,required=True)
            if op in ("open","bid","zone"):
                sub.add_argument("--zone",required=True)
            if op in ("zone","transfer","renew"):
                sub.add_argument("--public-key",required=True)
            if op=="transfer":
                sub.add_argument("--recipient-hash",required=True)
            if op=="resolve":
                sub.add_argument("--opening",type=Path)
            if op=="claim":
                sub.add_argument("--select",dest="selected",action="append",required=True)
            continue
        if op in ("prefix","lookup","resolve","expand","open","shares","claim"):
            sub.add_argument("name")
        if op in ("prefix","lookup","resolve","expand","open"):
            sub.add_argument("--history", required=True, type=Path)
        if op == "resolve":
            sub.add_argument("--opening", type=Path)
        if op in ("list","query","buyout","cancel","claim"):
            sub.add_argument("--lease", type=Path, required=op in ("list","claim"))
        if op in ("query","buyout","cancel","import-beef"):
            sub.add_argument("--outpoint", required=op=="import-beef", help="read BEEF from stdin for LIST txid:0")
            if op != "import-beef":
                sub.add_argument("--listing", type=Path)
        if op in ("bid","settle","transfer","renew","zone"):
            sub.add_argument("--previous", type=Path, required=True)
        if op in ("list","buyout","cancel","bid","settle","transfer","renew","zone"):
            sub.add_argument("--funding", type=Path, required=True)
            sub.add_argument("--funding-vout", type=int, required=True)
            sub.add_argument("--fee-sats", type=int, required=True)
            if op not in ("bid","settle"):
                sub.add_argument("--public-key", required=True)
        if op in ("bid","open","zone"):
            sub.add_argument("--zone", required=True)
        if op in ("bid","open"):
            sub.add_argument("--bidder", required=True)
            sub.add_argument("--quote", type=int, required=True)
        if op in ("claim","shares"):
            sub.add_argument("--source", dest="sources", action="append", type=Path, required=True)
        if op == "claim":
            sub.add_argument("--select", dest="selected", action="append", required=True)
        for kind,flag,convert in (("list","price-sats",int),("transfer","recipient-hash",str),
                                  ("bid","table",str),("open","gate",int)):
            if op == kind:
                sub.add_argument("--"+flag, type=convert, required=True)
    fields = vars(parser.parse_args(argv))
    try:
        for key in ("previous","lease","listing","funding"):
            if fields.get(key):
                fields[key] = read_tx(fields[key])
        if fields.get("outpoint"):
            fields["beef"] = sys.stdin.buffer.read(2*MAX_RAW_BYTES+9)
        if "history" in fields:
            with fields["history"].open("rb") as stream:
                fields["history"] = stream.read(8388609)
        if fields.get("opening"):
            fields["opening"] = json.loads(fields["opening"].read_bytes())
            if not isinstance(fields["opening"], dict):
                raise ValueError("expected record and offline_guard openings")
        if "sources" in fields:
            fields["sources"] = [read_tx(p) for p in fields["sources"]]
        result = execute(**fields)
    except (ValueError, OSError, KeyError, vm.ScriptError, BadSignatureError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, sort_keys=True))
    return 3 if result["status"]=="unavailable" else 0
