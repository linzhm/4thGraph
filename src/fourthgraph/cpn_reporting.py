"""Render verified CPN candidate comparisons from existing plans and receipts."""

from os.path import relpath
from pathlib import Path
from urllib.parse import quote

from fourthgraph.replay.cpn_receipt import replay_comparison_reasons, same_replay_workload, verify_replay_start
from fourthgraph.replay.cpn_start import load_starting_fixture, start_id
from fourthgraph.reporting import read_replay


def _read(path, output_dir):
    document, evidence = read_replay(path)
    return document, {**evidence, "file": relpath(path, output_dir)}


def _stage_bytes(verified):
    measurements = {}
    for name in verified["transaction_order"]:
        tx = verified["transactions"][name]
        inputs = tx.get("inputs")
        measurements[name] = {
            "transaction": tx["bytes"],
            "prevout_locks": sum(row["lock_bytes"] for row in inputs) if inputs is not None else None,
            "witnesses": sum(row["witness_bytes"] for row in inputs) if inputs is not None else None,
        }
    return measurements


def _deltas(measured, baseline):
    deltas = {}
    for stage, metrics in measured.items():
        prior = baseline.get(stage, {})
        deltas[stage] = {}
        for metric, value in metrics.items():
            previous = prior.get(metric)
            deltas[stage][metric] = value - previous if value is not None and previous is not None else None
    return deltas


def comparison_report(plan_path, fixture_path, baseline, candidates, receipts, output_dir):
    original, plan_ref = _read(plan_path, output_dir)
    plan = original.get("schedule_explanation", original)
    fixture = load_starting_fixture(fixture_path)
    expected = start_id(fixture)
    identities = [baseline, *candidates]
    paths = dict(receipts)
    if len(paths) != len(receipts) or len(set(identities)) != len(identities):
        raise ValueError("comparison candidates and receipt IDs must be unique")
    if set(paths) - set(identities) or set(identities) - plan["candidates"].keys():
        raise ValueError("comparison IDs must be in the CPN plan and receipts must name requested candidates")

    rows = []
    replayed = {}
    for identity in identities:
        planned = plan["candidates"][identity]
        row = {
            "candidate": identity, "eligible": planned["eligible"], "exclusions": planned["exclusions"],
            "plan_sha256": planned.get("plan_sha256"), "receipt": None,
            "replay_status": "not_run", "comparison_status": "not_run", "comparison_reasons": [],
            "evidence_scope": None, "controls": {}, "start_id": None,
            "measured_path_bytes": None, "measured_path_delta_bytes": None,
            "stage_order": [], "stage_bytes": {}, "stage_delta_bytes": {},
        }
        rows.append(row)
        if not row["eligible"] or identity not in paths:
            continue
        path = Path(paths[identity])
        row["receipt"] = {"file": relpath(path, output_dir)}
        try:
            receipt, row["receipt"] = _read(path, output_dir)
            verified = verify_replay_start(receipt, original=original, selected=identity)
        except (ImportError, IndexError, KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
            row.update(replay_status="replay_error", error=str(error))
            continue
        row.update(replay_status="verified", evidence_scope=verified["start"]["evidence_scope"],
                   chain_gang=verified["chain_gang"], bsv_node=verified["bsv_node"],
                   compiler_version=verified["compiler_version"],
                   artifact_sha256=verified["artifact_sha256"],
                   controls=verified["controls"], start_id=verified["start_id"],
                   measured_path_bytes=verified["measured_path_bytes"], stage_order=verified["transaction_order"],
                   stage_bytes=_stage_bytes(verified))
        replayed[identity] = (receipt, verified)

    baseline_replay = replayed.get(baseline)
    for row in rows:
        if row["replay_status"] != "verified":
            continue
        if baseline_replay is None:
            reasons = ["baseline_replay_unavailable"]
        else:
            left_receipt, left = baseline_replay
            right_receipt, right = replayed[row["candidate"]]
            reasons = replay_comparison_reasons(
                left, right, same_workload=same_replay_workload(left_receipt, right_receipt), expected_start_id=expected,
            )
        row.update(comparison_status="not_comparable" if reasons else "comparable", comparison_reasons=reasons)
        if not reasons:
            row["measured_path_delta_bytes"] = row["measured_path_bytes"] - rows[0]["measured_path_bytes"]
            row["stage_delta_bytes"] = _deltas(row["stage_bytes"], rows[0]["stage_bytes"])

    eligible = [row for row in rows if row["eligible"]]
    ranking = None
    if eligible and all(row["comparison_status"] == "comparable" for row in eligible):
        ordered = sorted(eligible, key=lambda row: (row["measured_path_bytes"], row["candidate"] != baseline,
                                                    row["candidate"]))
        ranking = [row["candidate"] for row in ordered]
    return {
        "schema_version": 1, "plan": plan_ref, "source_sha256": plan["source_sha256"],
        "starting_fixture": {"file": relpath(fixture_path, output_dir), "start_id": expected},
        "baseline_candidate": baseline, "rows": rows, "ranked_by_path_bytes": ranking,
        "metrics_scope": {
            "units": "bytes", "path": "signed deployment and positive spends, excluding funding and controls",
            "prevout_locks": "spent output scripts", "witnesses": "input scripts excluding CompactSize prefixes",
        },
    }


def _link(label, reference):
    return f"[{label}]({quote(reference['file'])})"


def _bytes(value, delta=None):
    if value is None:
        return "N/A"
    return f"{value} (N/A)" if delta is None else f"{value} ({delta:+d})"


def comparison_markdown(report):
    plan = _link("CPN plan", report["plan"])
    fixture = _link("Starting fixture", report["starting_fixture"])
    fixture_id = report["starting_fixture"]["start_id"]
    ranking = report["ranked_by_path_bytes"]
    rank_text = " → ".join(f"`{name}`" for name in ranking) if ranking else "Unavailable"
    lines = [
        "# CPN candidate comparison", "",
        f"Baseline `{report['baseline_candidate']}` · {plan} · {fixture} `{fixture_id}`", "",
        f"Measured path ranking · {rank_text}", "",
        "| Candidate | Eligibility | Replay / evidence | Comparison | Controls | Path (B, Δ) |",
        "| --- | --- | --- | --- | --- | ---: |",
    ]
    for row in report["rows"]:
        name = f"`{row['candidate']}`"
        receipt = row["receipt"]
        if receipt and "sha256" in receipt:
            name = _link(name, receipt)
        exclusions = ", ".join(f"`{reason['code']}`" for reason in row["exclusions"])
        eligibility = "eligible" if row["eligible"] else f"excluded ({exclusions})"
        evidence = " / ".join(filter(None, (row["replay_status"], row["evidence_scope"])))
        comparison = " / ".join((row["comparison_status"], *row["comparison_reasons"]))
        controls = ", ".join(f"{name} {verdict}" for name, verdict in row["controls"].items()) or "N/A"
        size = _bytes(row["measured_path_bytes"], row["measured_path_delta_bytes"])
        lines.append(f"| {name} | {eligibility} | {evidence} | {comparison} | {controls} | {size} |")
    lines.extend([
        "", "Synthetic evidence uses offline Script replay with pinned chain-gang.",
        "Path bytes include signed deployment and positive spends. Stage deltas compare matching stage names.",
        "Locks count spent output scripts. Witnesses count input scripts without their CompactSize length prefixes.",
        "", "| Candidate | Stage | Signed tx (B, Δ) | Prevout locks (B, Δ) | Witnesses (B, Δ) |",
        "| --- | --- | ---: | ---: | ---: |",
    ])
    for row in report["rows"]:
        for stage in row["stage_order"]:
            metrics = row["stage_bytes"][stage]
            deltas = row["stage_delta_bytes"].get(stage, {})
            cells = [_bytes(metrics[key], deltas.get(key)) for key in ("transaction", "prevout_locks", "witnesses")]
            lines.append("| " + " | ".join([f"`{row['candidate']}`", f"`{stage}`", *cells]) + " |")
    return "\n".join(lines) + "\n"
