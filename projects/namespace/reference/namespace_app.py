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


def _spend(action, *, previous, funding, funding_vout, fee_sats, public_key=None, recipient_hash=None,
           zone=None, bidder=None, quote=None, table=None):
    owner_action = action in ("transfer","renew","zone")
    policy = _policy("transfer-five-v8" if owner_action else "raises-five-v9")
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


def execute(action, **materials):
    """One in-process entry for CLI and applications. No policy or proof override."""
    if action in ("root","prefix","lookup","resolve","expand","open"):
        result = _path(action, **materials)
    elif action in ("query","import-beef","list","buyout","cancel"):
        result = _sale(action, **materials)
    elif action in ("bid","settle","transfer","renew","zone"):
        result = _spend(action, **materials)
    elif action in ("shares","claim"):
        result = _shares(action, **materials)
    else:
        raise ValueError("unsupported application operation")
    return dict(result, action=action, chain_verified=False, currentness="unknown", scope="offline_fixture")


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_subparsers(dest="action", required=True)
    for op in ("root","prefix","lookup","resolve","expand","open","query","import-beef","list","buyout",
               "cancel","bid","settle","transfer","renew","zone","shares","claim"):
        sub = actions.add_parser(op, allow_abbrev=False)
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
