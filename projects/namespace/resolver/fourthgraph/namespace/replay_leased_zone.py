#!/usr/bin/env python3
"""Replay actual parent and delegated child Leases through the Zone WASM API."""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / part) for part in ("python", "fourthgraph/lineage_snark")]

from prepare_bid_steps import REGTEST_GENESIS, _policy, _require, _root_outpoint
from yns_fourthgraph import FOURTHGRAPH_REVISION, _fields
from yns_namespace import approved_operation, read_approved
from yns_gossip import ConfirmedEvents, _display_hash
from yns_lease_lineage import LeaseSourceVerifier
from yns_spend_checkpoint import prepare_spend_checkpoint


def rules_id(program, lease):
    preimage = b"YNS/leased-zone/rules/v1\x00"
    return sha256(preimage + b"".join(sha256(code).digest()
                                     for code in (program.root_lock, program.pair.code, lease.code))).hexdigest()


def _view(checkout, snapshot):
    feed = ConfirmedEvents(snapshot["checkpoint"], checkout)
    target = _display_hash("selected tip", snapshot["target"])
    feed.register_branch(snapshot["headers"], snapshot["transaction_counts"], target=target)
    _require(feed.target_height(target) == snapshot["height"], "fixture height differs from the selected branch")
    return feed, target


def _source(feed, target, lane, *, root, program, lease, rules):
    _fields("rooted Zone lane", lane, ("root_outpoint", "lease_outpoint", "beef", "blocks", "records"))
    _require(lane["root_outpoint"] == root, "lane does not bind the selected Root outpoint")
    verifier = LeaseSourceVerifier(root_outpoint=root, program=program, lease=lease)
    verifier.advance(bytes.fromhex(lane["beef"]), feed, target=target, final_outpoint=lane["lease_outpoint"])
    candidate, _, (height, position) = verifier.lease_candidate(feed, target=target)
    head = {
        "chain": REGTEST_GENESIS.hex(), "target": target, "height": feed.target_height(target),
        "root": root, "outpoint": candidate["lease_outpoint"], "round_id": candidate["round_id"],
        "rules": rules, "zone_root": candidate["zone_root"], "expiry_height": candidate["expiry_height"],
    }
    return head, candidate["owner_hash"], {"height": height, "transaction_index": position}


def _coverage_blocks(feed, target, first_height, snapshots):
    by_hash = {}
    for snapshot in snapshots:
        for role in ("parent", "child"):
            for block in snapshot[role]["blocks"]:
                digest = feed.tx.hash256(bytes.fromhex(block["header_hex"]))[::-1].hex()
                _require(by_hash.setdefault(digest, block) == block, "conflicting archived bodies for one block")
    blocks = []
    for height in range(first_height, feed.target_height(target) + 1):
        digest = feed.block_at_height(target, height)
        _require(digest in by_hash, "archive is missing a selected block for shared currentness")
        blocks.append(by_hash[digest])
    return blocks


def _invoke(command, request):
    response = subprocess.run(command, input=json.dumps(request, separators=(",", ":")),
                              text=True, capture_output=True, check=True, timeout=30)
    return json.loads(response.stdout)


@approved_operation
def replay(checkout, manifest, approved, native, node_receipt, *, parent_root, selected_tip):
    _require(node_receipt["schema"] == "yns.zone-regtest/1" and node_receipt["status"] == "pass"
             and node_receipt["fourthgraph_revision"] == FOURTHGRAPH_REVISION
             and node_receipt["chain_id"] == REGTEST_GENESIS.hex(), "expected an approved Zone regtest receipt")
    _require(node_receipt["target"] == selected_tip, "receipt does not use the requested verification tip")
    program, lease = _policy(checkout)
    rules = rules_id(program, lease)
    _require(node_receipt["rules"] == rules, "receipt rules differ from compiled 4thGraph policies")

    def wasm(request, *, rejected=False):
        command = ("node", "--no-warnings", str(Path(__file__).with_name("call.mjs")), str(manifest), approved,
                   "state", request["command"])
        reply = _invoke(command, request)
        if rejected:
            _require(reply["status"] == "error" and reply["code"] == "rejected", "WASM accepted invalid Zone evidence")
            return
        _require(reply["status"] == "ok", reply.get("detail", "WASM failed"))
        _require(reply["value"] == _invoke((str(native),), request), "WASM and native Zone results differ")
        return reply["value"]

    def sources(snapshot, feed, target):
        parent = _source(feed, target, snapshot["parent"], root=parent_root, program=program, lease=lease, rules=rules)
        child_root = snapshot["child"]["root_outpoint"]
        child = _source(feed, target, snapshot["child"], root=child_root, program=program, lease=lease, rules=rules)
        return parent, child

    def observe(feed, target, snapshots, *candidates):
        first = min(created["height"] for _, _, created in candidates)
        blocks = _coverage_blocks(feed, target, first, snapshots)
        outpoints = [head["outpoint"] for head, _, _ in candidates]
        prepared = prepare_spend_checkpoint(
            feed, chain=REGTEST_GENESIS.hex(), target=target,
            anchor=feed.block_at_height(target, first - 1), blocks=blocks, outpoints=outpoints,
        )
        built = _invoke((str(native),), prepared)
        observations = [wasm({
            "command": "verify_spend_checkpoint", "checkpoint": built["checkpoint"], "proof": proof,
            "query": {"outpoint": head["outpoint"], "created": created},
        }) for (head, _, created), proof in zip(candidates, built["proofs"], strict=True)]
        _require(all(item["status"] == "unspent" for item in observations[:2]),
                 "a proposed Zone outpoint has been spent in the selected view")
        return observations, {
            "checkpoint": built["checkpoint"], "blocks_checked": len(blocks),
            "transaction_bytes_checked": sum(len(raw) // 2 for block in blocks for raw in block["transactions"]),
            "proof_bytes": [len(json.dumps(proof, separators=(",", ":")).encode()) for proof in built["proofs"]],
        }

    def request(snapshot, parent, child, name, kind):
        proof = wasm({"command": "prove_leased_zone", "name": name, "kind": kind,
                      "parent_records": snapshot["parent"]["records"],
                      "child_records": snapshot["child"]["records"] if child else None})
        return {"command": "verify_leased_zone", "name": name, "kind": kind,
                "parent": parent, "child": child, "proof": proof}

    feed, target = _view(checkout, node_receipt)
    proposed_parent, proposed_child = sources(node_receipt, feed, target)
    previous = node_receipt["before_transfer"]
    prior_feed, prior_target = _view(checkout, previous)
    _require(feed.block_at_height(target, previous["height"]) == prior_target,
             "before-transfer view is outside the selected branch")
    prior_parent, prior_child = sources(previous, prior_feed, prior_target)
    observe(prior_feed, prior_target, (previous,), prior_parent, prior_child)
    seen, shared_coverage = observe(feed, target, (node_receipt, previous),
                                   proposed_parent, proposed_child, prior_parent)
    _require(seen[2]["status"] == "spent", "old parent proved current after a confirmed transfer")
    shared_coverage["superseded_parent"] = seen[2]
    parent, owner, _ = proposed_parent
    child, _, _ = proposed_child
    old_parent, old_owner, _ = prior_parent
    old_child, _, _ = prior_child
    _require(owner != old_owner and parent["outpoint"] != old_parent["outpoint"]
             and parent["round_id"] == old_parent["round_id"] and parent["zone_root"] == old_parent["zone_root"],
             "parent transfer did not preserve the exact scoped Zone while changing control")

    before = request(previous, old_parent, old_child, "api.pay.mo", "KEY")
    after = request(node_receipt, parent, child, "api.pay.mo", "KEY")
    direct = request(node_receipt, parent, None, "www.mo", "A")
    resolved = wasm(after)
    _require(wasm(before) == (resolved | {"authority": old_child}), "existing delegated key changed after parent transfer")
    advertised_key = next(row["value"] for row in node_receipt["child"]["records"]
                          if row["key"] == {"relative": "api", "kind": "KEY"})
    _require(resolved["status"] == "record" and resolved["authority"] == child
             and resolved["value"] == advertised_key, "delegated record did not use the authenticated child Zone")
    addressed = wasm(direct)
    _require(addressed["status"] == "record" and addressed["authority"] == parent
             and addressed["value"] == "192.0.2.10", "www.mo did not use the parent Zone")

    _require(wasm(after | {"child": None})["status"] == "evidence_unavailable",
             "a proved cut with missing child evidence fell back to the parent")
    absent = wasm(request(node_receipt, parent, child, "missing.pay.mo", "KEY"))
    _require(absent["status"] == "record_absent" and absent["authority"] == child,
             "the child Zone could not prove an absent record")
    wasm(after | {"child": old_child}, rejected=True)
    wasm(after | {"child": parent}, rejected=True)
    wrong = deepcopy(after)
    wrong["proof"]["record"]["value"] = "wrong key"
    wasm(wrong, rejected=True)
    without_cut = [row for row in node_receipt["parent"]["records"]
                   if row["key"] != {"relative": "pay", "kind": "YNSDELEGATION"}]
    false_absence = wasm({"command": "prove_leased_zone", "name": "api.pay.mo", "kind": "KEY",
                          "parent_records": without_cut, "child_records": None})
    wasm(after | {"proof": false_absence, "child": None}, rejected=True)

    def size(proof):
        return len(json.dumps(proof, separators=(",", ":")).encode())

    result = {"status": "pass", "target": target, "height": parent["height"], "parent": parent, "child": child,
            "www.mo": {"value": addressed["value"], "zone_proof_bytes": size(direct["proof"])},
            "api.pay.mo": {"value": resolved["value"], "zone_proof_bytes": size(after["proof"])},
            "missing.pay.mo": "record_absent", "shared_coverage": shared_coverage,
            "negative_checks": ["missing_child", "child_on_another_view", "wrong_child_root", "altered_record",
                                "false_cut_absence", "spent_parent"]}
    if "after_expiry" in node_receipt:
        later = node_receipt["after_expiry"]
        later_feed, later_tip = _view(checkout, later)
        _require(later_feed.block_at_height(later_tip, parent["height"]) == target,
                 "expiry view does not descend from the selected parent transfer")
        later_parent, later_child = sources(later, later_feed, later_tip)
        seen, later_coverage = observe(later_feed, later_tip, (later, node_receipt),
                                       later_parent, later_child, proposed_child)
        _require(seen[2]["status"] == "spent", "child renewal did not consume the previous control output")
        later_coverage["superseded_child"] = seen[2]
        expired, _, _ = later_parent
        renewed, _, _ = later_child
        _require(expired["outpoint"] == parent["outpoint"] and expired["height"] == expired["expiry_height"]
                 and renewed["outpoint"] != child["outpoint"] and renewed["round_id"] == child["round_id"]
                 and renewed["height"] < renewed["expiry_height"], "expected an expired parent and a renewed live child")
        lookup = wasm(request(later, expired, renewed, "api.pay.mo", "KEY"))
        _require(lookup["status"] == "expired" and lookup["authority"] == expired,
                 "an expired parent delegated a live answer")
        result["after_expiry"] = {"height": expired["height"], "tip": later_tip,
                                  "status": "expired", "child_expiry": renewed["expiry_height"],
                                  "shared_coverage": later_coverage}
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--native", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--receipt-sha256", required=True)
    parser.add_argument("--parent-root", type=_root_outpoint, required=True, help="locally approved mo Root outpoint")
    parser.add_argument("--target", required=True, help="locally selected block hash")
    args = parser.parse_args(argv)
    try:
        result = replay(args.fourthgraph, args.manifest, args.manifest_sha256, args.native.resolve(strict=True),
                        read_approved(args.receipt, args.receipt_sha256), parent_root=args.parent_root,
                        selected_tip=_display_hash("locally selected target", args.target))
    except subprocess.CalledProcessError as error:
        parser.exit(2, f"{parser.prog}: {error.stderr.strip()}\n")
    except (ImportError, KeyError, OSError, ValueError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
