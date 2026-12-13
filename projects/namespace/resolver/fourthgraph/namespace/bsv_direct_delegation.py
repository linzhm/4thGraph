"""Verify an ordinary delegated direct-pay Lease on one approved BSV view."""

from bsv_direct_compact import LABEL, verify_compact_parent
from bsv_offchain_authority import POLICY_KIND, _call_state, _verified_child
from bsv_zone_io import check_query, decode, record_opening_value
from wasm_session import WasmSession
from yns_beef import _feed_operation
from yns_bsv_coverage import REQUEST_SCHEMA, _verify_coverage
from yns_direct_bundle import MAX_DELEGATION_CONTEXT_BYTES, decode_bytes, expand_coverage
from yns_direct_fixed_source import _verify_confirmed_direct_fixed_source, compile_direct_fixed_profile
from yns_fourthgraph import _fields
from yns_lease_lineage import _confirmed_transactions, _outpoint


DELEGATED_LOOKUP_SCHEMA = "yns.direct-delegated-lookup/1"
DELEGATED_COMPACT_SCHEMA = "yns.direct-delegated-lookup/2"
DELEGATION_KIND = "YNSDELEGATION"


def _open(wasm, root, relative, kind, proof):
    return record_opening_value(_call_state(
        wasm, "verify_zone_record", root=root, key={"relative": relative, "kind": kind}, proof=proof,
    ))


def _head(chain_config, root, lease):
    view = chain_config["view"]
    return {
        "chain": chain_config["chain"],
        "target": view["target"],
        "height": view["height"],
        "root": root,
        "outpoint": lease["lease_outpoint"],
        "round_id": lease["round_id"],
        "rules": chain_config["rules"],
        "zone_root": lease["zone_root"],
        "expiry_height": lease["expiry_height"],
    }


def _coverage_events(indexed, first_height=0):
    return [{"block_hash": event.block, "position": event.position[1],
             "transaction_hex": event.tx.serialize().hex()}
            for event in indexed.values() if event.height >= first_height]


def _current_heads(feed, view, first_height, blocks, indexed, outpoints):
    target = view["target"]
    if type(blocks) is not list or len(blocks) != view["height"] - first_height + 1:
        raise ValueError("coverage must run from the earlier current Lease head to the selected target")
    counts = {}
    for height in range(first_height, view["height"] + 1):
        block_hash, header = feed.header_at_height(target, height)
        counts[block_hash] = header.transaction_count
    report = _verify_coverage(
        {"schema": REQUEST_SCHEMA, "tracked_outpoints": outpoints,
         "blocks": expand_coverage(blocks, _coverage_events(indexed, first_height))},
        feed.tx, target=target, transaction_counts=counts, anchor=feed.block_at_height(target, first_height - 1),
    )
    return not report["spends"]


@_feed_operation
def verify_delegation(config, chain_config, feed, name, kind, delegation, *, spend_claims=(), compact_provenance=None):
    """Authenticate the same cut at child OPEN and at the selected query view."""
    from bsv_direct_lookup import _check_profile, _local_profile

    _check_profile(chain_config)
    check_query(name, kind)
    if kind == DELEGATION_KIND:
        raise ValueError("delegation cuts are reserved")
    labels = name.split(".")
    child_label, parent_label = labels[-2:]
    apex = f"{child_label}.{parent_label}"
    child_relative = labels[0] if len(labels) == 3 else "@"

    view = chain_config["view"]
    target, height = view["target"], view["height"]
    unavailable = {"status": "evidence_unavailable", "target": target, "height": height}
    _fields("direct delegated proof", delegation,
            ("schema", "target", "parent", "child", "beef_b64", "blocks", "cut_at_open", "zone",
             "parent_policy", "child_policy", "child_cut"))
    schema = delegation["schema"]
    compact = schema == DELEGATED_COMPACT_SCHEMA
    if (schema not in (DELEGATED_LOOKUP_SCHEMA, DELEGATED_COMPACT_SCHEMA) or delegation["target"] != target
            or type(height) is not int or feed.target_height(target) != height):
        raise ValueError("expected a direct delegated proof for the independently approved view")
    _fields("direct delegated child lane", delegation["child"], ("path_txids", "lease_outpoint"))
    zone = _fields("direct delegated Zone proof", delegation["zone"], ("cut", "record"))
    if (delegation["child_cut"] is None) != (child_relative == "@"):
        raise ValueError("only a child apex query omits the deeper cut opening")

    beef = decode_bytes(delegation["beef_b64"], max_bytes=MAX_DELEGATION_CONTEXT_BYTES)
    indexed = _confirmed_transactions(beef, feed, target)
    profile = compile_direct_fixed_profile(feed, **_local_profile(chain_config["chain"], chain_config["fourthgraph"]))
    parent_root = chain_config["root_outpoint"]
    if compact:
        if compact_provenance is None or parent_label.encode("ascii") != LABEL:
            raise ValueError("compact delegation requires a locally approved verifier for the parent")
        child_point = delegation["child"]["lease_outpoint"]
        child_txid, _ = _outpoint("child admission", child_point)
        if child_txid not in indexed:
            raise ValueError("delegation BEEF must include the exact child admission")
        blocks = expand_coverage(delegation["blocks"], _coverage_events(indexed))
        parent, child_unspent = verify_compact_parent(chain_config, feed, profile, compact_provenance,
                                                     delegation["parent"], blocks, indexed, child_point)
        if not child_unspent:
            return unavailable
    else:
        _fields("direct delegated parent lane", delegation["parent"], ("path_txids", "lease_outpoint"))
        parent = _verify_confirmed_direct_fixed_source(
            indexed, feed, root_outpoint=parent_root, label=parent_label, profile=profile, **delegation["parent"],
        )
    parent_lease, _, parent_position = parent.lease_candidate(feed, target=target)

    with WasmSession(config.manifest, config.manifest_sha256) as wasm:
        cut_value = _open(wasm, parent_lease["zone_root"], child_label, DELEGATION_KIND, zone["cut"])
        if cut_value is None:
            return unavailable
        cut = _fields("delegated authority cut", decode(cut_value.encode("utf-8")),
                      ("parent_round_id", "child_root", "child_round_id", "child_rules"))
        if cut["parent_round_id"] != parent_lease["round_id"] or cut["child_rules"] != chain_config["rules"]:
            raise ValueError("delegation cut does not match the parent round and approved child rules")

        child_root = cut["child_root"]
        child = _verify_confirmed_direct_fixed_source(
            indexed, feed, root_outpoint=child_root, label=child_label, profile=profile, **delegation["child"],
        )
        child_lease, _, child_position = child.lease_candidate(feed, target=target)
        if cut["child_round_id"] != child_lease["round_id"]:
            raise ValueError("delegation cut does not match the authenticated child round")
        opened_under = _open(wasm, parent.zone_before(child.opening_position), child_label, DELEGATION_KIND,
                             delegation["cut_at_open"])
        if opened_under != cut_value:
            raise ValueError("current cut was not active when the child OPEN confirmed")

        if not compact and not _current_heads(
                feed, view, min(parent_position[0], child_position[0]), delegation["blocks"], indexed,
                [parent_lease["lease_outpoint"], child_lease["lease_outpoint"]]):
            return unavailable

        parent_head = _head(chain_config, parent_root, parent_lease)
        child_head = _head(chain_config, child_root, child_lease)
        policy_opening = _call_state(
            wasm, "verify_leased_zone", parent=parent_head, child=child_head, name=apex,
            kind=POLICY_KIND, proof={"cut": zone["cut"], "record": delegation["child_policy"]},
        )
        status = policy_opening["status"]
        effective_expiry = min(parent_lease["expiry_height"], child_lease["expiry_height"])
        result = {"status": status, "target": target, "height": height, "lease": child_lease,
                  "parent_lease": parent_lease, "effective_expiry_height": effective_expiry}
        if status == "evidence_unavailable":
            return unavailable
        if status == "expired":
            if height < effective_expiry:
                raise ValueError("Zone WASM returned the wrong delegation expiry")
            return result
        authority = _verified_child(apex, target, height, parent_head, child_head, child_lease["owner_hash"],
                                    policy_opening)
        if _open(wasm, parent_lease["zone_root"], "@", POLICY_KIND, delegation["parent_policy"]) is not None:
            return {**result, "status": "unsupported"}
        if child_relative != "@" and _open(wasm, child_lease["zone_root"], child_relative, DELEGATION_KIND,
                                          delegation["child_cut"]) is not None:
            return unavailable
        if spend_claims:
            result["lease_spends"] = child.spend_edges(spend_claims)
        if authority.policy_value is not None:
            return {**result, "status": "signed",
                    "authority": {"context": authority.context, "policy_value": authority.policy_value}}
        if zone["record"] is None:
            return unavailable
        value = _open(wasm, child_lease["zone_root"], child_relative, kind, zone["record"])
        result["status"] = "record_absent" if value is None else "record"
        if value is not None:
            result["value"] = value
        return result
