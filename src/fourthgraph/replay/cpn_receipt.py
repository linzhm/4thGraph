"""Validate the selected plan and rerun the saved Script checks with chain-gang."""

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.differential import is_chain_gang_script_rejection
from fourthgraph.bsv.transaction import Transaction
from fourthgraph.replay.cpn_start import observed_start, start_id
from fourthgraph.reporting import cpn_receipt_scope, cpn_recorded_verdict, transaction_from_record
from fourthgraph.workflow.cpn import apply, check_effect
from fourthgraph.workflow.proof_planner import planned_build


def _check_scripts(tx, parents, context, *, expected):
    try:
        validate_at_heights(tx, parents, **context)
    except (OSError, RuntimeError, ValueError) as error:
        if not is_chain_gang_script_rejection(error):
            raise ValueError(f"chain-gang verification failed for {tx.txid()}: {error}") from error
        if expected:
            raise ValueError(f"chain-gang rejected {tx.txid()}: {error}") from error
        return str(error)
    else:
        if not expected:
            raise ValueError(f"chain-gang accepted control {tx.txid()}")
    return None


def verify_replay(receipt, *, original=None, selected=None):
    scope = cpn_receipt_scope(receipt)
    node_observed = scope == "regtest"
    chain = chain_metadata()
    if chain["commit"] != CONTEXT_PIN or receipt["chain_gang"]["commit"] != CONTEXT_PIN:
        raise ValueError("receipt verification requires the pinned height-aware chain-gang")
    build = receipt["build"]
    identity, plan = planned_build(build, original=original, selected=selected)

    names = [template["name"] for template in build["templates"]]
    if [row["step"] for row in receipt["spends"]] != names or not names:
        raise ValueError("the receipt does not execute the selected workflow in order")
    bootstrap = Transaction.parse(bytes.fromhex(receipt["bootstrap"]["raw"]))
    parents = {bootstrap.txid_wire(): (bootstrap, receipt["bootstrap"]["height"])}
    activation = receipt["deployment"]["validation_context"]["activation_height"]
    marking, checked, seen = {}, {}, {}

    def run(row, tx, expected):
        ctx = row["validation_context"]
        actual = [parents[txin.txid] for txin in tx.inputs]
        heights = [height for _, height in actual]
        if (ctx["activation_height"] != activation or list(ctx["utxo_heights"]) != heights
                or any(height >= ctx["spend_height"] for height in heights)):
            raise ValueError("inconsistent previous transaction heights")
        reason = _check_scripts(tx, [parent for parent, _ in actual], ctx, expected=expected)
        if not node_observed and reason != row["chain_gang"]["error"]:
            raise ValueError(f"chain-gang verdict changed for {tx.txid()}")
        return True

    rows = (receipt["deployment"], *receipt["spends"])
    for name, row in zip(("deploy", *names), rows, strict=True):
        tx = transaction_from_record(row, node_observed=node_observed)
        height = row["validation_context"]["spend_height"]
        if not cpn_recorded_verdict(row, scope) or (node_observed and row["bsv_node"]["height"] != height):
            raise ValueError(f"missing or inconsistent {scope} evidence for {name}")
        effect = check_effect(plan, plan.index(name), tx, marking,
                              validate=lambda tx, _: run(row, tx, True), next_height=height)
        marking = apply(marking, effect)
        checked[name] = {"txid": tx.txid(), "bytes": row["bytes"], "chain_gang": True}
        if not node_observed:
            checked[name]["inputs"] = [
                {"prevout": prevout, "lock_bytes": len(parents[txin.txid][0].outputs[txin.vout].script),
                 "witness_bytes": len(txin.script)}
                for txin, prevout in zip(tx.inputs, row["previous"], strict=True)
            ]
        parents[tx.txid_wire()] = tx, height
        seen[name] = tx

    controls = receipt["rejections"]
    if set(controls) != {"reordered_outputs"}:
        raise ValueError("missing reordered-output control")
    row = controls["reordered_outputs"]
    control = transaction_from_record(row, node_observed=node_observed)
    original = seen[names[-1]]
    if (row["step"] != names[-1] or len(original.outputs) != 2 or control.outputs != original.outputs[::-1]
            or tuple(v.outpoint() for v in control.inputs) != tuple(v.outpoint() for v in original.inputs)
            or not cpn_recorded_verdict(row, scope, control="reordered_outputs")):
        raise ValueError("invalid reordered-output control")
    run(row, control, False)

    total = sum(row["bytes"] for row in rows)
    if receipt["measured_path_bytes"] != total:
        raise ValueError("measured transaction byte total does not match the receipt")
    return {"candidate": identity, "artifact_sha256": build["artifact_sha256"], "plan_sha256": plan.digest,
            "measured_path_bytes": total, "chain_gang": chain, "transactions": checked,
            "controls": {"reordered_outputs": "rejected"},
            "bsv_node": "recorded regtest verdicts" if node_observed else "not run"}


def _workload(receipt):
    build = receipt["build"]
    report = build["schedule_explanation"]
    return (report["source_sha256"], report["imports"], report["request"], build["compiler_version"],
            build["optimization"], build.get("sighash", build.get("sighash_families")), build["word_builds"])


def same_replay_workload(baseline, candidate):
    return _workload(baseline) == _workload(candidate)


def verify_replay_start(receipt, *, original=None, selected=None):
    row = verify_replay(receipt, original=original, selected=selected)
    start = observed_start(receipt, require_synthetic=False)
    build = receipt["build"]
    row.update(start_id=start_id(start), start=start, compiler_version=build["compiler_version"],
               source_sha256=build["schedule_explanation"]["source_sha256"],
               transaction_order=["deploy", *(spend["step"] for spend in receipt["spends"])])
    return row


def replay_comparison_reasons(left, right, *, same_workload, expected_start_id):
    reasons = []
    if any(row["start"]["evidence_scope"] != "synthetic" for row in (left, right)):
        reasons.append("regtest_snapshot_unavailable")
    if left["start_id"] != right["start_id"]:
        reasons.append("starting_state_mismatch")
    if not same_workload:
        reasons.append("workload_or_policy_mismatch")
    if expected_start_id is not None and any(row["start_id"] != expected_start_id for row in (left, right)):
        reasons.append("starting_fixture_mismatch")
    return reasons


def compare_replay_starts(baseline, candidate, *, fixture=None, original=None, selected=None):
    """Verify both receipts independently before reporting measured differences."""
    left = verify_replay_start(baseline, original=original, selected=selected)
    same_workload = same_replay_workload(baseline, candidate)
    right = verify_replay_start(candidate, original=original if same_workload else None)
    expected = start_id(fixture) if fixture is not None else None
    reasons = replay_comparison_reasons(left, right, same_workload=same_workload, expected_start_id=expected)
    result = {"schema_version": 1, "baseline": left, "candidate": right, "expected_start_id": expected,
              "status": "not_comparable" if reasons else "comparable", "reasons": reasons}
    if not reasons:
        result["measured_path_delta_bytes"] = right["measured_path_bytes"] - left["measured_path_bytes"]
    return result
