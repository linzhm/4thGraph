#!/usr/bin/env python3
"""Export the verified OPEN and two BID transactions from a pinned node receipt."""

import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from struct import pack
import sys

YNS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(YNS / part) for part in ("python", "fourthgraph")]

from yns_namespace import approved_operation, approved_session, load_namespace
from yns_beef import export_beef_v1, verify_beef_v1
from yns_fourthgraph import FOURTHGRAPH_REVISION, _fields
from yns_gossip import ConfirmedEvents, _display_hash
from yns_lease_lineage import LeaseSourceVerifier, _pair_fields, verify_lease_lineage


MAGIC = b"YNSBID01"
REGTEST_GENESIS = bytes.fromhex("0f9188f13cb7b2c71f2a335e3a4fc328bf5beb436012afca590b1a11466e2206")
PAYOUT = bytes.fromhex("4f99bbf75707e44bc2afa65337dece914e817aac")


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _root_outpoint(value):
    txid, separator, index = value.rpartition(":")
    try:
        parsed = int(index)
        _require(separator and 0 <= parsed <= 0xFFFFFFFF, "invalid Root output index")
        return {"txid": _display_hash("Root transaction", txid), "vout": parsed}
    except ValueError as error:
        raise argparse.ArgumentTypeError("expected the authentic Root as TXID:VOUT") from error


def _row(step, raw, transaction, state, count, filename, state_file=None):
    # This suffix follows the fixed 272-byte image-bound context in the guest journal.
    suffix = transaction.txid_wire() + state.next_fields() + pack("<I", count)
    return {
        "file": filename, "raw_bytes": len(raw), "raw_sha256": sha256(raw).hexdigest(),
        "txid": transaction.txid(), "txid_wire": transaction.txid_wire().hex(),
        "block_hash": step["block_hash"], "height": step["height"], "round_id": state.round_id.hex(),
        "leader_hash": state.leader.hex(), "zone_root": state.zone.hex(),
        "price_satoshis": state.price, "bid_count": count, "journal_suffix_hex": suffix.hex(),
        **({"state_file": state_file, "state_sha256": sha256(suffix).hexdigest()} if state_file else {}),
    }


def _policy(checkout):
    with approved_session(checkout):
        namespace = load_namespace(checkout)
        lease = namespace.compile_lease(renewal_recipient=PAYOUT)
        program = namespace.compile_root(chain_id=REGTEST_GENESIS, payout_hash=PAYOUT,
                                         lease_code=lease.code, credential_amount=22_000)
        return program, lease


def _root_wire(pair, root_outpoint):
    return pair.tx.Input(bytes.fromhex(root_outpoint["txid"])[::-1], root_outpoint["vout"]).outpoint()


def _context(pair, root_outpoint, opening, initial):
    context = (MAGIC + REGTEST_GENESIS[::-1] + _root_wire(pair, root_outpoint) + opening.txid_wire()
               + initial.round_id + pack("<Q", pair.credential_amount) + sha256(pair.code).digest()
               + initial.next_fields())
    _require(len(context) == 240, "wrong guest context byte length")
    return context


@approved_operation
def prepare_client(checkout, *, feed, target, root_outpoint, opening_beef, terminal_beef, expected_terminal):
    """Derive context and 92-byte state from the opening prefix and one confirmed BID.

    The caller selects a native-valid branch and independently authenticates
    its transaction counts in the feed. Verify the recursive receipt against
    these outputs to establish the missing BID transitions.
    """
    target = _display_hash("selected target", target)
    _fields("expected terminal BID", expected_terminal, ("txid", "vout"))
    expected_txid = _display_hash("expected terminal BID txid", expected_terminal["txid"])
    _require(type(expected_terminal["vout"]) is int and expected_terminal["vout"] == 0,
             "expected terminal BID must identify role zero")
    program, lease = _policy(checkout)
    pair = program.pair

    opening_events = verify_beef_v1(opening_beef, feed, target=target)
    _require(len(opening_events) == 3, "opening BEEF must contain Root, Free and OPEN")
    opening_event = opening_events[-1]
    opening = pair.tx.Transaction.parse(bytes.fromhex(opening_event["transaction_hex"]))
    source = LeaseSourceVerifier(root_outpoint=root_outpoint, program=program, lease=lease)
    checked = source.advance(opening_beef, feed, target=target, final_outpoint={"txid": opening.txid(), "vout": 0})
    _require([step["operation"] for step in checked["events"]] == ["root", "allocation", "open"],
             "opening BEEF did not prove the fixed Root to OPEN path")
    free = pair.tx.Transaction.parse(bytes.fromhex(opening_events[-2]["transaction_hex"]))
    initial = program.first_state(free, *_pair_fields(opening.outputs[0], pair))

    terminal_event, = verify_beef_v1(terminal_beef, feed, target=target, expected_txids=[expected_txid])
    previous = (feed.target_height(opening_event["block_hash"]), opening_event["position"])
    confirmed = (feed.target_height(terminal_event["block_hash"]), terminal_event["position"])
    _require(confirmed > previous, "terminal BID must follow the verified OPEN")
    terminal = pair.tx.Transaction.parse(bytes.fromhex(terminal_event["transaction_hex"]))
    _require(len(terminal.inputs) == len(terminal.outputs) == 3, "expected the fixed final BID shape")
    leader, zone, price = _pair_fields(terminal.outputs[0], pair)
    state = replace(initial, leader=leader, zone=zone, price=price)
    _require(terminal.outputs[:2] == pair.pair_outputs(state), "terminal BID outputs do not match the verified round")
    return _context(pair, root_outpoint, opening, initial), terminal.txid_wire() + state.next_fields()


@approved_operation
def prepare(checkout, receipt_raw, *, receipt_sha256, root_outpoint, target):
    """Verify against the selected node context and build deterministic guest bytes."""
    target = _display_hash("selected target", target)
    _require(sha256(receipt_raw).hexdigest() == receipt_sha256.lower(), "node receipt SHA-256 mismatch")
    receipt = json.loads(receipt_raw)
    _require(receipt["schema"] == "yns.lease-lifecycle-regtest/1" and receipt["status"] == "pass"
             and receipt["fourthgraph_revision"] == FOURTHGRAPH_REVISION
             and receipt["node"] == "Bitcoin SV version v1.2.3"
             and receipt["chain_id"] == REGTEST_GENESIS.hex(), "expected the approved persistent Lease regtest profile")
    source = receipt["beef_v1"]
    _require(source["target"] == target, "receipt does not describe the selected target")
    payload = bytes.fromhex(source["full"]["hex"])
    _require(sha256(payload).hexdigest() == source["full"]["sha256"] and len(payload) == source["full"]["bytes"],
             "full source BEEF digest or size mismatch")
    program, lease = _policy(checkout)
    pair = program.pair
    feed = ConfirmedEvents(source["checkpoint"], checkout)
    feed.register_branch(source["headers"], source["transaction_counts"], target=target)

    point_proofs = verify_beef_v1(payload, feed, target=target)
    by_txid = {}
    for point in point_proofs:
        raw = bytes.fromhex(point["transaction_hex"])
        actual = pair.tx.Transaction.parse(raw)
        by_txid[actual.txid()] = raw, actual
    terminal = {"txid": next(reversed(by_txid)), "vout": 0}

    def verify(proof):
        return verify_lease_lineage(proof, feed, target=target, root_outpoint=root_outpoint,
                                    final_outpoint=terminal, program=program, lease=lease)

    steps = verify(payload)["events"]
    _require([item["operation"] for item in steps[:6]] == ["root", "allocation", "open", "bid", "bid", "settle"],
             "expected the fixed Root, Free, OPEN, BID, BID, SETTLE trajectory")
    _, free = by_txid[steps[1]["txid"]]
    open_bytes, opening = by_txid[steps[2]["txid"]]
    initial = program.first_state(free, *_pair_fields(opening.outputs[0], pair))
    context = _context(pair, root_outpoint, opening, initial)

    files = {"context.bin": context, "open.raw": open_bytes}
    bids = []
    for count, step in enumerate(steps[3:5], start=1):
        raw, transaction = by_txid[step["txid"]]
        leader, zone, price = _pair_fields(transaction.outputs[0], pair)
        next_state = replace(initial, leader=leader, zone=zone, price=price)
        filename = f"bid-{count}.raw"
        state_file = f"bid-{count}.state"
        files[filename] = raw
        row = _row(step, raw, transaction, next_state, count, filename, state_file)
        files[state_file] = bytes.fromhex(row["journal_suffix_hex"])
        bids.append(row)

    # Keep authenticated BUMPs for all other stages; inclusion evidence alone
    # still verifies, but omission must fail exact YNS predecessor recovery.
    for event in point_proofs:
        feed.ingest(event)
    missing = export_beef_v1(feed, target=target, txids=[txid for txid in by_txid if txid != bids[0]["txid"]])
    try:
        verify(missing)
    except ValueError as error:
        _require("missing confirmed YNS predecessor" in str(error), "BID omission failed at the wrong boundary")
    else:
        raise ValueError("verified source unexpectedly omitted a BID")

    opening_beef = export_beef_v1(feed, target=target, txids=[step["txid"] for step in steps[:3]])
    expected_terminal = {"txid": bids[-1]["txid"], "vout": 0}
    terminal_beef = export_beef_v1(feed, target=target, txids=[expected_terminal["txid"]])
    # The pinned receipt supplies the fixture's native-valid headers and counts.
    # A fresh client feed preloads only that view, without producer inventory.
    view = {key: source[key] for key in ("checkpoint", "headers", "transaction_counts", "target")}
    client_feed = ConfirmedEvents(view["checkpoint"], checkout)
    client_feed.register_branch(view["headers"], view["transaction_counts"], target=target)
    client_context, client_state = prepare_client(
        checkout, feed=client_feed, target=target, root_outpoint=root_outpoint,
        opening_beef=opening_beef, terminal_beef=terminal_beef, expected_terminal=expected_terminal,
    )
    _require(client_context == context and len(client_state) == 92 and client_state == files["bid-2.state"][:-4]
             and not client_feed.inventory(), "client inputs differ from independently replayed BID state")
    view_bytes = (json.dumps(view, separators=(",", ":")) + "\n").encode()
    client_files = {
        "client-open.beef": opening_beef,
        "client-terminal.beef": terminal_beef,
        "client.state": client_state,
        "client-view.json": view_bytes,
    }
    files.update(client_files)

    manifest = {
        "schema": "yns.bid-steps-fixture/1",
        "scope": "host validation of selected regtest BEEF and fixed Root to Lease lineage; guest context has no image ID",
        "receipt_sha256": receipt_sha256.lower(),
        "fourthgraph_revision": FOURTHGRAPH_REVISION,
        "selected_target": target,
        "selected_height": feed.target_height(target),
        "network_genesis": REGTEST_GENESIS.hex(),
        "root_outpoint": root_outpoint,
        "root_outpoint_wire": _root_wire(pair, root_outpoint).hex(),
        "round_domain": program.round_domain.hex(),
        "pair_code_sha256": sha256(pair.code).hexdigest(),
        "credential_satoshis": pair.credential_amount,
        "opening_floor_satoshis": program.minimum_price,
        "context": {"file": "context.bin", "bytes": len(context), "sha256": sha256(context).hexdigest()},
        "open": _row(steps[2], open_bytes, opening, initial, 0, "open.raw"),
        "bids": bids,
        "omitted_first_bid_rejected": True,
        "client": {
            "scope": "Root to OPEN and final BID inclusion; recursive receipt separately verifies BID history",
            "expected_terminal": expected_terminal,
            "source_bytes": len(opening_beef) + len(terminal_beef),
            "view_origin": "pinned node receipt; consumers independently authenticate headers and transaction counts",
            "header_wire_bytes": 80 * len(view["headers"]),
            "files": {name: {"bytes": len(data), "sha256": sha256(data).hexdigest()}
                      for name, data in client_files.items()},
        },
    }
    return files, manifest


def _client_main(argv):
    parser = argparse.ArgumentParser(description="Prepare independently anchored inputs for the final BID verifier.")
    parser.add_argument("--fourthgraph", type=Path, required=True)
    parser.add_argument("--view", type=Path, required=True, help="local authenticated header and count view")
    parser.add_argument("--view-sha256", required=True, help="digest approved independently of the proof service")
    parser.add_argument("--target", required=True)
    parser.add_argument("--root-outpoint", type=_root_outpoint, required=True)
    parser.add_argument("--terminal-txid", required=True, help="independently selected BID transaction ID")
    parser.add_argument("--opening-beef", type=Path, required=True)
    parser.add_argument("--terminal-beef", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="new directory for the verifier inputs")
    args = parser.parse_args(argv)
    try:
        target = _display_hash("selected target", args.target)
        raw_view = args.view.read_bytes()
        _require(sha256(raw_view).hexdigest() == args.view_sha256.lower(), "unapproved view digest")
        view = _fields("client view", json.loads(raw_view), ("checkpoint", "headers", "transaction_counts", "target"))
        _require(view["target"] == target, "client view does not match the independently selected target")
        feed = ConfirmedEvents(view["checkpoint"], args.fourthgraph)
        feed.register_branch(view["headers"], view["transaction_counts"], target=target)
        context, state = prepare_client(
            args.fourthgraph, feed=feed, target=target, root_outpoint=args.root_outpoint,
            opening_beef=args.opening_beef.read_bytes(), terminal_beef=args.terminal_beef.read_bytes(),
            expected_terminal={"txid": args.terminal_txid, "vout": 0},
        )
        args.output.mkdir()
        (args.output / "context.bin").write_bytes(context)
        (args.output / "client.state").write_bytes(state)
    except (ImportError, KeyError, OSError, ValueError) as error:
        parser.exit(2, f"BID verifier input preparation failed: {error}\n")
    print(args.output)
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["client"]:
        return _client_main(argv[1:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--receipt-sha256", required=True)
    parser.add_argument("--root-outpoint", type=_root_outpoint, required=True)
    parser.add_argument("--target", required=True, help="independently selected block hash")
    parser.add_argument("--output", type=Path, required=True, help="new directory for the verified fixture")
    args = parser.parse_args(argv)
    try:
        files, manifest = prepare(args.fourthgraph, args.receipt.read_bytes(), receipt_sha256=args.receipt_sha256,
                                  root_outpoint=args.root_outpoint, target=args.target)
        args.output.mkdir()
        for name, data in files.items():
            (args.output / name).write_bytes(data)
        (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    except (ImportError, KeyError, OSError, ValueError) as error:
        parser.exit(2, f"bid step export failed: {error}\n")
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
