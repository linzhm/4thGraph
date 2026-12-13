"""Mine an ordinary parent Zone cut and two 1/16 direct-pay Lease lineages."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shlex
import subprocess
from tempfile import TemporaryDirectory

from namespace_project._fixture import _key
from namespace_project.direct_fixed_bid import _pair_state
from namespace_project.direct_fixed_evidence import export_delegation
from verify_direct_fixed_delivery_node import allocate_path, confirm, deliver_mo, fund_path, mine, mine_auction, zone_root
from verify_direct_fixed_lifecycle_node import RENEW_PAYMENT, TRANSITION_FEE, confirm_transition
from verify_node import node

MAX_CHILD_RECORDS_BYTES = 64 * 1024


def _record(relative, kind, value):
    return {"key": {"relative": relative, "kind": kind}, "value": value}


def _outpoint(transaction):
    return {"txid": transaction.txid(), "vout": 0}


def _view(row):
    return {"target": row["block"], "height": row["height"]}


def _zone(command, records):
    request = json.dumps({"command": "zone_root", "records": records}, separators=(",", ":"))
    result = subprocess.run(command, input=request, capture_output=True, text=True, timeout=30, check=True)
    return zone_root(json.loads(result.stdout)["zone"])


def _read_child_records(path):
    with path.open("rb") as source:
        raw = source.read(MAX_CHILD_RECORDS_BYTES + 1)
    if len(raw) > MAX_CHILD_RECORDS_BYTES:
        raise ValueError("child records exceed the fixture input limit")
    records = json.loads(raw.decode("utf-8"))
    if (type(records) is not list or not any(
            type(record) is dict and record.get("key") == {"relative": "@", "kind": "YNSOFFLINE"}
            and type(record.get("value")) is str for record in records
    )):
        raise ValueError("expected a JSON record array with the child's apex YNSOFFLINE policy")
    return records


def exercise(rpc, version, *, zone_command, child_rules, evidence, view_out,
             signed_records=None, transfer_child=False, on_view=None, authorize_child_transfer=None,
             wasm_auction=None, renew_child=False, authorize_child_renew=None, wasm_lease=None):
    """Run the fixture and optionally present verified exports at each live tip.

    Call ``on_view(phase, export)`` synchronously at ``current`` and at the
    optional ``child_transfer`` or ``child_live_renew`` phase.
    ``export(evidence_path, view_path)`` writes that prefix while its tip is
    still selected by the node. Each owner callback uses the PreparedLease
    contract; ``wasm_lease`` selects the builder for the live renewal.
    """
    if transfer_child and renew_child:
        raise ValueError("choose either the child transfer or the live child renewal")
    if transfer_child and signed_records is None:
        raise ValueError("the optional child transfer requires signed child records")
    if renew_child and signed_records is None:
        raise ValueError("the live child renewal requires signed child records")
    events = {}
    parent_initial = [_record("www", "A", "192.0.2.45")]
    child_records = [_record("api", "A", "192.0.2.47")] if signed_records is None else signed_records
    parent = deliver_mo(rpc, version, winner_zone_root=_zone(zone_command, parent_initial), events=events,
                        wasm_auction=wasm_auction)
    rows = parent.report["confirmed"].copy()
    settled_parent = rows[-1]
    parent_height = settled_parent["height"]

    # The child root is an ordinary Path root. Its authority comes from the
    # authenticated parent Zone cut, not from this transaction's funding edge.
    transition_funding = (TRANSITION_FEE, TRANSITION_FEE, TRANSITION_FEE + RENEW_PAYMENT, TRANSITION_FEE)
    if transfer_child:
        transition_funding += (TRANSITION_FEE,)
    elif renew_child:
        transition_funding += (TRANSITION_FEE + RENEW_PAYMENT,)
    child_root = fund_path(parent.policy, parent.path, parent.root, len(parent.root.outputs) - 1, "pay",
                           extra_funding=transition_funding)
    rows.append(confirm(rpc, parent.address, "child_root", child_root, (parent.root,), events=events))
    child_free, child_path_rows = allocate_path(rpc, parent.address, parent.policy, parent.path, child_root, "pay",
                                               events=events, prefix="child_")
    rows.extend(child_path_rows)
    parent_active = parent_initial.copy()
    updated_parent, cut = None, None

    def install_cut(opening):
        nonlocal updated_parent, cut
        child_state, _, _ = _pair_state(opening, parent.policy)
        cut = {"parent_round_id": parent.report["lease_round"], "child_root": _outpoint(child_root),
               "child_round_id": child_state[1:33].hex(), "child_rules": child_rules.hex()}
        parent_active.append(_record("pay", "YNSDELEGATION", json.dumps(cut, separators=(",", ":"))))
        updated_parent, update = confirm_transition(
            rpc, parent.address, parent.policy, parent.settled, child_root, 7,
            action="update", signer=_key(6), settlement_height=parent_height, events=events,
            prefix="parent_", zone=_zone(zone_command, parent_active),
        )
        rows.append(update)

    child_winner = _key(12)
    child_settled, _, round_id, child_auction = mine_auction(
        rpc, parent.address, parent.policy, child_free, child_root, "pay",
        opener=_key(11)[2], winner=child_winner[2],
        initial_zone=sha256(b"direct-delegation-opening-zone").digest(),
        final_zone=_zone(zone_command, child_records), gate_height=rows[-1]["height"] + 6,
        events=events, prefix="child_", before_open=install_cut, wasm_auction=wasm_auction,
    )
    if updated_parent is None or rows[-1]["height"] >= child_auction[0]["height"] or cut["child_round_id"] != round_id.hex():
        raise ValueError("child OPEN must follow the confirmed parent cut for its actual round")
    rows.extend(child_auction)
    settled_child = rows[-1]

    parent_endpoint, transfer = confirm_transition(
        rpc, parent.address, parent.policy, updated_parent, child_root, 8,
        action="transfer", signer=_key(6), settlement_height=parent_height, events=events,
        prefix="parent_", owner=_key(8)[2],
    )
    child_endpoint, renewal = confirm_transition(
        rpc, parent.address, parent.policy, child_settled, child_root, 9,
        action="renew", signer=child_winner, settlement_height=settled_child["height"],
        events=events, prefix="child_",
    )
    rows.extend((transfer, renewal))
    parent_current = [_record("www", "A", "192.0.2.48"), parent_active[-1]]
    parent_endpoint, post_update = confirm_transition(
        rpc, parent.address, parent.policy, parent_endpoint, child_root, 10,
        action="update", signer=_key(8), settlement_height=parent_height, events=events,
        prefix="parent_post_", zone=_zone(zone_command, parent_current),
    )
    rows.append(post_update)
    views = {"settlement": _view(settled_parent), "delegated": _view(settled_child),
             "renewed": _view(renewal), "current": _view(post_update)}
    zones = {"parent_initial": parent_initial, "parent_active": parent_active,
             "parent_current": parent_current, "child": child_records}
    live_renewal = None

    def routes_at_tip():
        return {
            "parent": {"label": "mo", "root_outpoint": _outpoint(parent.root),
                       "settlement_outpoint": _outpoint(parent.settled), "lease_outpoint": _outpoint(parent_endpoint),
                       "path_events": ["path_m", "path_mo"]},
            "child": {"label": "pay", "root_outpoint": _outpoint(child_root),
                      "settlement_outpoint": _outpoint(child_settled), "lease_outpoint": _outpoint(child_endpoint),
                      "path_events": [event["operation"] for event in child_path_rows]},
        }

    def export_at_tip(routes):
        view_rows, view_events, view_targets = tuple(rows), events.copy(), views.copy()
        view_renewal = live_renewal

        def export_prefix(evidence_path, view_path):
            exported = export_delegation(rpc, evidence_path, view_path, genesis=parent.report["chain"],
                                         checkpoint=parent.checkpoint, rows=view_rows, events=view_events,
                                         views=view_targets, routes=routes, zones=zones, signed=signed_records is not None)
            if wasm_auction is not None:
                operations = {"open", "bid", "settle", "child_open", "child_bid", "child_settle"}
                exported["wasm_auction"] = parent.report["wasm_auction"] | {"domains": ["mo", "pay.mo"]}
                exported["confirmed"] = [row for row in view_rows if row["operation"] in operations]
            if view_renewal is not None:
                exported["holder_renewal"] = view_renewal
                if wasm_receipt := view_renewal.get("wasm_lease"):
                    exported["wasm_lease"] = {**wasm_receipt, "confirmed": [view_renewal]}
            return exported

        return export_prefix

    if on_view is not None:
        on_view("current", export_at_tip(routes_at_tip()))
    if transfer_child:
        child_endpoint, child_transfer = confirm_transition(
            rpc, parent.address, parent.policy, child_endpoint, child_root, 11,
            action="transfer", signer=child_winner, settlement_height=settled_child["height"],
            events=events, prefix="child_", owner=_key(13)[2], owner_signer=authorize_child_transfer,
        )
        rows.append(child_transfer)
        views["child_transfer"] = _view(child_transfer)
        if on_view is not None:
            on_view("child_transfer", export_at_tip(routes_at_tip()))
    elif renew_child:
        expiry = min(post_update["lease_expiry_height"], renewal["lease_expiry_height"])
        if post_update["height"] + 1 >= expiry:
            raise ValueError("the next block is outside the active delegated Lease term")
        child_endpoint, live_renewal = confirm_transition(
            rpc, parent.address, parent.policy, child_endpoint, child_root, 11,
            action="renew", signer=child_winner, settlement_height=settled_child["height"],
            events=events, prefix="child_live_", owner_signer=authorize_child_renew, wasm_lease=wasm_lease,
            expected_tip=post_update["block"],
        )
        rows.append(live_renewal)
        views["child_live_renew"] = _view(live_renewal)
        if on_view is not None:
            on_view("child_live_renew", export_at_tip(routes_at_tip()))
    parent_expiry = post_update["lease_expiry_height"]
    last_height = rows[-1]["height"]
    child_expiry = (live_renewal or renewal)["lease_expiry_height"]
    if not last_height < parent_expiry < child_expiry:
        raise ValueError("fixture must reach parent expiry while the renewed child is live")
    expiry_tip = mine(rpc, parent.address, parent_expiry - last_height)
    for endpoint in (parent_endpoint, child_endpoint):
        coin = json.loads(rpc("gettxout", endpoint.txid(), 0, "false") or "null")
        if coin is None or coin["bestblock"] != expiry_tip:
            raise ValueError("both final outpoints must remain unspent at parent expiry")

    views["expiry"] = {"target": expiry_tip, "height": parent_expiry}
    routes = routes_at_tip()
    archived = export_at_tip(routes)(evidence, view_out)
    report = {**parent.report, "confirmed": rows, "routes": routes, "zones": zones, "evidence": archived}
    if wasm_auction is not None:
        report["wasm_auction"] = report["wasm_auction"] | {"domains": ["mo", "pay.mo"]}
    return report


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--zone-command", required=True, help="argv string for the fixture Zone root builder")
    parser.add_argument("--child-rules", type=zone_root, required=True, help="approved child rule digest")
    parser.add_argument("--child-records", type=Path, help="JSON record array with the child's apex YNSOFFLINE policy")
    parser.add_argument("--transfer-child", action="store_true", help="transfer the signed child Lease at H126")
    parser.add_argument("--export-evidence", type=Path, required=True, help="new delegated evidence file")
    parser.add_argument("--export-view", type=Path, required=True, help="new independent view file")
    args = parser.parse_args()
    command = shlex.split(args.zone_command)
    if not command:
        parser.error("provide a Zone root command")
    if args.transfer_child and args.child_records is None:
        parser.error("--transfer-child requires --child-records")
    try:
        signed_records = None if args.child_records is None else _read_child_records(args.child_records)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if args.export_evidence.resolve() == args.export_view.resolve():
        parser.error("evidence and view must use separate files")
    for output in (args.export_evidence, args.export_view):
        if output.exists() or not output.parent.is_dir():
            parser.error("export requires a new file in an existing directory")
    with TemporaryDirectory(prefix="namespace-delegation-node-") as directory:
        with node(Path(directory).resolve()) as (rpc, version):
            report = exercise(rpc, version, zone_command=command, child_rules=args.child_rules,
                              evidence=args.export_evidence, view_out=args.export_view,
                              signed_records=signed_records, transfer_child=args.transfer_child)
            print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
