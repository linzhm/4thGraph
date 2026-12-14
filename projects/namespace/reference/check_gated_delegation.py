"""Unsigned ordering and identity checks. No chain or Zone authentication."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from check_history_input import ROOT, require, tx
from check_history_v8 import _frame
from namespace_project.path import PathState, compile_path
from bsv_direct_compact import _CompactLease
from yns_direct_fixed_source import VerifiedDirectLease, _LeaseHead
from yns_fourthgraph import _fields


def cut_for(report, zone):
    key = {"relative": report["routes"]["child"]["label"], "kind": "YNSDELEGATION"}
    values = [row["value"] for row in report["zones"][zone] if row["key"] == key]
    require(len(values) <= 1, "ambiguous delegation record")
    return values[0] if values else None


def check(directory):
    report = json.loads((ROOT / "docs/measurements/direct-fixed-delegation-regtest.json").read_bytes())
    rows = {row["operation"]: row for row in report["confirmed"]}
    child = report["routes"]["child"]
    require(rows["child_root"]["inputs"] == [rows["root"]["txid"] + ":6"], "unexpected funding")
    require(rows["parent_update"]["inputs"] == [rows["settle"]["txid"] + ":0",
                                                rows["child_root"]["txid"] + ":7"], "wrong UPDATE")
    require(rows[child["path_events"][0]]["inputs"][0] == rows["child_root"]["txid"] + ":0",
            "different Path origin")
    require(rows["child_open"]["inputs"][0] == rows[child["path_events"][-1]]["txid"] + ":0",
            "different Free")
    order = ["settle", "child_root", *child["path_events"], "parent_update", "child_open"]
    heights = [rows[name]["height"] for name in order]
    require(heights == sorted(set(heights)), "wrong grant order")
    require(cut_for(report, "parent_initial") is None, "unexpected prior cut")
    active = cut_for(report, "parent_active")
    require(active and active == cut_for(report, "parent_current"), "cut changed")
    fields = ("parent_round_id", "child_root", "child_round_id", "child_rules")
    cut = _fields("delegated authority cut", json.loads(active), fields)
    require(cut["parent_round_id"] == report["lease_round"] and
            cut["child_root"] == child["root_outpoint"] == {"txid": rows["child_root"]["txid"], "vout": 0},
            "cut does not name the recorded child")
    # Use selectors as opaque Zone identifiers. No Zone proof or Lease is manufactured.
    expiry = heights[0] + report["lease_term_blocks"]
    positions = [(heights[0], 0), (heights[-2], 0)]
    heads = tuple(_LeaseHead(SimpleNamespace(position=pos), bytes(20), bytes([i]) * 32, expiry)
                  for i, pos in enumerate(positions))
    native = VerifiedDirectLease(None, heads, bytes.fromhex(report["lease_round"]), (0, 0), ())
    compact = _CompactLease(None, None, tuple(
        ({"zone_root": h.zone.hex(), "expiry_height": expiry}, None, h.event.position) for h in heads))
    for resolver in (native, compact):
        for position, index in (((heights[1], 0), 0), (positions[1], 0), ((heights[-1], 0), 1)):
            require(resolver.zone_before(position) == heads[index].zone.hex(), "wrong effective Zone")

    def read(name):
        return tx.Transaction.parse((directory / (name + ".tx")).read_bytes())

    root, first, last, opened, one, two, settle = map(
        read, ("root", "path1", "path2", "open", "bid1", "bid2", "settle-no-proof"))
    path = compile_path(last.outputs[0])
    expected = path.path(PathState())

    def unique_origin(outputs):
        return outputs[0] == expected and sum(o.script == expected.script for o in outputs) == 1

    require(unique_origin(root.outputs) and not unique_origin((*root.outputs, expected)),
            "expected a unique initial Path at index zero")
    require(path.state(first.outputs[2]).prefix == b"a" and path.state(last.outputs[2]).prefix == b"ab",
            "different allocated label")
    tail = b"".join(_frame({"transaction_hex": item.serialize().hex()}) for item in (one, two))
    require((directory / "bids").read_bytes() == b"\x02\x00" + tail + b"\x00", "different BID frames")
    for current, previous, indices in ((first, root, (0,)), (last, first, (2,)), (opened, last, (0,)),
                                       (one, opened, (0, 1)), (two, one, (0, 1)), (settle, two, (0, 1))):
        for i, vout in enumerate(indices):
            require(current.inputs[i].outpoint() == tx.Input(previous.txid_wire(), vout).outpoint(),
                    "unexpected control edge")
    journal = (directory / "frontier.journal").read_bytes()
    require(len(journal) == 584 and journal[136:172] == tx.Input(root.txid_wire(), 0).outpoint()
            and journal[180:212] == opened.txid_wire() and journal[212:244] == two.txid_wire()
            and journal[276:308] == opened.outputs[0].script[3:35], "unexpected journal")
    require(cut["child_root"] != {"txid": root.txid(), "vout": 0}
            and cut["child_round_id"] != journal[276:308].hex(), "recheck the recorded grant")
    require(len(settle.inputs) == 3 and settle.inputs[2].outpoint() == tx.Input(root.txid_wire(), 4).outpoint()
            and root.outputs[4].script == b"\x51\x87", "recheck the SETTLE funding lock")
    try:
        _fields("delegated authority cut", dict(cut, proof_outpoint={"txid": root.txid(), "vout": 4}), fields)
    except ValueError as exc:
        require("unknown fields" in str(exc), str(exc))
    else:
        raise ValueError("recheck delegation schema")
    print("Recorded grant heights", heights, "both selectors agree")
    print("Gated graph has distinct root and round, funding-only input 2, no proof grant")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
