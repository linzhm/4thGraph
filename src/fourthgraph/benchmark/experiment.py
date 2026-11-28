"""Compile, execute, compare and replay bounded Forth experiments."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from hashlib import sha256
from itertools import chain, combinations, islice, product
import json
from pathlib import Path
import platform
import sys
from time import monotonic, perf_counter_ns

from fourthgraph import PROJECT_VERSION
from fourthgraph.bsv.artifacts import describe_script
from fourthgraph.compiler.formula_experiment import MAX_DEPTH, RULES, enumerate_orders, validate_rules
from fourthgraph.compiler.call_sites import normalize_bindings
from fourthgraph.compiler.script_builder import ScriptBuilder
from fourthgraph.compiler.script_formula import FORMULA_PASSES, validate_formula_passes
from .fixtures import CALL_SITE_FIXTURES, FIXTURES, SPEND_FIXTURES
from .attribution import compare as compare_attribution
from .spend_fixture import check_spends, spend_profile

SCHEMA = "4thgraph.formula-experiment/1"
LIMIT = 32
WORKERS = 4
TARGET = "bsv-genesis/canonical-bounded-scriptnum"
ROOT = Path(__file__).resolve().parents[1]


def digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return sha256(data).hexdigest()


def pass_sets():
    return [list(plan) for n in range(len(FORMULA_PASSES)+1) for plan in combinations(FORMULA_PASSES, n)
            if "search" not in plan or "stack" in plan]


def binding_plans(sites, *, combine):
    alternatives = {row["site"]: tuple({"site": row["site"], "kernel": choice["kernel"]}
                                      for choice in row["candidates"]
                                      if choice["eligible"] and choice["kernel"] != row["kernel"])
                    for row in sites}
    groups = [options for _, options in sorted(alternatives.items()) if options]
    yield {}
    for count in range(1, (len(groups) if combine else 1) + 1):
        for selected_sites in combinations(groups, count):
            for bindings in product(*selected_sites):
                yield {"bindings": list(bindings)}


def capabilities():
    return {"schema": SCHEMA, "compiler": PROJECT_VERSION, "target": TARGET,
            "fixtures": {name: list(fix.implementations) for name, fix in FIXTURES.items()},
            "call_site_fixtures": {name: {"axis": "call-site", "enumerate": "bindings",
                                          "combination_mode": "binding-combinations"}
                                   for name in CALL_SITE_FIXTURES},
            "evaluations": {"formula": {"default": True}, "spend": {"fixtures": tuple(SPEND_FIXTURES)}},
            "selection_limits": {"max_payload_bytes": "observed fixture main plus alternate stack payload"},
            "plan_sets": pass_sets(), "requires": {"search": ["stack"]},
            "ordered_rules": RULES, "max_rule_depth": MAX_DEPTH, "max_candidates": LIMIT, "max_workers": WORKERS,
            "stages": ["formula", "graph", "terminal schedule and emission"], "commands": ["run", "next", "replay"]}


def freeze(fixture):
    # Include actual implementation files and resolved Forth imports, even for a dirty checkout.
    components = sorted(ROOT.rglob("*.py"))
    sources = {key: fixture.source(key) for key in fixture.implementations}
    source = sources[fixture.name]
    builder = (fixture.builder(source) if fixture.name in CALL_SITE_FIXTURES
               else ScriptBuilder(source.decode(), formula_passes=()))
    vectors = list(fixture.vectors())
    frozen = {"schema": SCHEMA, "compiler_version": PROJECT_VERSION, "python": platform.python_version(),
              "fixture": fixture.name, "entry": fixture.entry, "target": TARGET, "engine": "fourthgraph.bsv.evaluate",
              "sources": {k: sha256(v).hexdigest() for k, v in sources.items()},
              "dependencies": [asdict(lib) for lib in builder.library_imports],
              "tool_sha256": digest({str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest() for p in components}),
              "vectors_sha256": digest(vectors), "vector_count": len(vectors)}
    return frozen, sources


def plan_spec(raw, fixture):
    if fixture.name in CALL_SITE_FIXTURES:
        if not isinstance(raw, dict) or set(raw) - {"bindings", "parent_id"}:
            raise ValueError(f"{fixture.name} plans accept bindings with the source and internal passes fixed")
        return {"implementation": fixture.name, "rules": [], "passes": [],
                "bindings": normalize_bindings(raw.get("bindings", []))}
    if not isinstance(raw, dict) or set(raw) - {"passes", "rules", "implementation", "parent_id"}:
        raise ValueError("candidate must contain only passes, rules, implementation or parent_id")
    passes = raw.get("passes", [])
    if not isinstance(passes, list) or any(not isinstance(p, str) for p in passes):
        raise ValueError("passes must be an array of names")
    implementation = raw.get("implementation", fixture.name)
    if implementation not in fixture.implementations:
        raise ValueError("unknown registered implementation")
    return {"implementation": implementation, "rules": list(validate_rules(raw.get("rules", []))),
            "passes": list(validate_formula_passes(passes))}


def compile_row(raw, fixture, sources, frozen, trace):
    row = {"requested": raw, "compile": {"status": "failed"}, "test": {"status": "not_run"}}
    started = perf_counter_ns()
    try:
        spec = plan_spec(raw, fixture)
        row.update(id=digest([digest(frozen), spec, raw.get("parent_id")]), applied=spec)
        source = sources[spec["implementation"]]
        call_site = fixture.name in CALL_SITE_FIXTURES
        if call_site:
            builder = fixture.builder(source)
            code, sites = builder.emit_plan(fixture.entry, spec["bindings"])
            lowering = {"call_sites": sites}
        else:
            builder = ScriptBuilder(source.decode(), formula_passes=spec["passes"],
                                    experimental_rules=spec["rules"], trace_formulas=trace)
            code, lowering = builder.emit(fixture.entry, b""), builder.formulas[fixture.entry]
        if [asdict(lib) for lib in builder.library_imports] != frozen["dependencies"]:
            raise ValueError("dependencies differ from the frozen contract")
        elapsed = perf_counter_ns() - started
        row.update(compile={"status": "passed", "lowering": lowering},
                   artifact=describe_script(code, listing=trace), source_sha256=frozen["sources"][spec["implementation"]])
        if trace and not call_site:
            row["trace"] = {"formula_snapshots": builder.formula_snapshots[fixture.entry],
                            "target_stack_plan": builder.formula_stack_plans[fixture.entry]}
    except (ValueError, TypeError, KeyError) as exc:
        elapsed = perf_counter_ns() - started
        row["compile"]["diagnostic"] = str(exc)
    row["compile"]["elapsed_ns"] = elapsed
    return row


def stable(row):
    fields = ("requested", "id", "source_sha256", "applied", "artifact", "test", "next", "trace", "selection")
    return {**{key: row.get(key) for key in fields},
            **({"attribution_comparison": row["attribution_comparison"]} if "attribution_comparison" in row else {}),
            "metrics": {key: value for key, value in row.get("metrics", {}).items() if key != "compile_ns"},
            "delta": {key: value for key, value in row.get("delta", {}).items() if not key.endswith("_ns_observed")},
            "compile": {key: value for key, value in row["compile"].items() if key != "elapsed_ns"}}


def report_id(report):
    request = report["request"]
    return digest([report["snapshot"], request["axis"], request.get("parent_run"), request.get("max_payload_bytes"),
                   report["baseline"], report["baseline_bytes"], report.get("baseline_path_bytes"),
                   report["ranking"], report["winner_including_parents"], [stable(row) for row in report["candidates"]]])


def matching_baseline(axis, fixture, eligible, parents, previous):
    if not eligible:
        return None
    plan = dict(eligible[0]["applied"])
    if axis == "call-site":
        plan["bindings"] = []
    elif axis == "A":
        plan.update(passes=[], rules=[])
    else:
        plan["implementation"] = fixture.name
    for row in chain(eligible, parents.values()):
        if row["applied"] == plan:
            baseline = {"id": row["id"], "applied": plan, "bytes": row["artifact"]["bytes"]}
            if "spend" in row["test"]:
                baseline["path_bytes"] = row["test"]["spend"]["max_bytes"]["path_bytes"]
            return baseline
    inherited = previous["baseline"] if previous else None
    return inherited if inherited is not None and inherited["applied"] == plan else None


def counted(value, low, high, name):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be an integer in [{low},{high}]")
    return value


def selectable(row):
    return row["test"]["status"] == "passed" and row.get("selection", {}).get("eligible", True)


def run(request, previous=None, *, replaying=False):
    if not isinstance(request, dict) or set(request) - {"fixture","plans","workers","trace","snapshot","parent_run",
                                                        "axis","max_candidates","time_ms","enumerate","depth","terminal",
                                                        "evaluation", "max_payload_bytes", "attribution"}:
        raise ValueError("unknown experiment request fields")
    payload_limit = request.get("max_payload_bytes")
    if "max_payload_bytes" in request and (type(payload_limit) is not int or payload_limit < 0):
        raise ValueError("max_payload_bytes must be a nonnegative integer")
    name = request["fixture"]
    call_site = name in CALL_SITE_FIXTURES
    fixture = CALL_SITE_FIXTURES[name]() if call_site else FIXTURES[name]
    evaluation = request.get("evaluation", "formula")
    if evaluation not in ("formula", "spend"):
        raise ValueError("choose formula or spend evaluation")
    spend = evaluation == "spend"
    attribution = request.get("attribution", False)
    if type(attribution) is not bool or (attribution and not spend):
        raise ValueError("attribution requires boolean true with spend evaluation")
    profile = spend_profile(fixture) if spend else None
    frozen, sources = freeze(fixture)
    if spend:
        frozen["spend"] = profile
    identity = digest(frozen)
    if request.get("snapshot", identity) != identity:
        raise ValueError("frozen snapshot mismatch")
    if bool(previous) != bool(request.get("parent_run")):
        raise ValueError("follow-up requires its parent report")
    if previous and (previous["snapshot"] != identity or previous["run_id"] != request["parent_run"]
                     or previous["run_id"] != report_id(previous)):
        raise ValueError("parent run or snapshot mismatch")
    if previous and previous["request"].get("max_payload_bytes") != payload_limit:
        raise ValueError("follow-up must keep the parent's max_payload_bytes")
    axis = request.get("axis", "call-site" if call_site else "A")
    if axis not in (("call-site",) if call_site else ("A", "B")):
        raise ValueError("binding fixtures require the call-site axis and formula fixtures require axis A or B")
    plans = request.get("plans")
    mode = request.get("enumerate")
    truncated = False
    if mode is not None:
        if plans is not None:
            raise ValueError("enumeration requires a request without explicit plans")
        if axis == "call-site" and mode in ("bindings", "binding-combinations"):
            _, sites = fixture.builder(sources[fixture.name]).emit_plan(fixture.entry, [])
            plans = list(islice(binding_plans(sites, combine=mode == "binding-combinations"), LIMIT + 1))
            truncated = len(plans) > LIMIT
            plans = plans[:LIMIT]
        elif axis == "A" and mode == "sets":
            plans = [{"passes": p} for p in pass_sets()]
        elif axis == "A" and mode == "orders":
            ir = ScriptBuilder(sources[fixture.name].decode(), formula_passes=()).formula_ir[fixture.entry]
            terminal = request.get("terminal", ["stack"])
            orders = enumerate_orders(ir, request.get("depth", MAX_DEPTH))
            candidates = ({"rules": list(order), "passes": terminal} for order in orders)
            # The unoptimized anchor gives next() a verified path delta even
            # when every ordered candidate uses a nonempty terminal plan.
            if terminal:
                candidates = chain(({},), candidates)
            plans = list(islice(candidates, LIMIT + 1))
            truncated = len(plans) > LIMIT
            plans = plans[:LIMIT]
        else:
            raise ValueError("unknown enumeration mode")
    minimum = 0 if replaying else 1
    if not isinstance(plans, list) or not minimum <= len(plans) <= LIMIT:
        raise ValueError(f"submit between {minimum} and {LIMIT} plans")
    if not all(isinstance(p, dict) for p in plans):
        raise ValueError("each plan must be an object")
    if axis == "A" and len({p.get("implementation", fixture.name) for p in plans}) > 1:
        raise ValueError("axis A freezes the source")
    workers = counted(request.get("workers", 1), 1, WORKERS, "workers")
    limit = counted(request.get("max_candidates", LIMIT), 1, LIMIT, "max_candidates")
    timeout = counted(request.get("time_ms", 60_000), 1, 300_000, "time_ms")
    trace = request.get("trace", False)
    if type(trace) is not bool:
        raise ValueError("trace must be boolean")
    parents = {r["id"]: r for r in previous["candidates"] if r["test"]["status"] == "passed"} if previous else {}
    for p in plans:
        if previous or "parent_id" in p:
            parent = parents.get(p.get("parent_id"))
            if not parent:
                raise ValueError("parent candidate missing or unverified")
            spec = plan_spec(p, fixture)
            prior = parent["applied"]
            if (axis == "A" and prior["implementation"] != spec["implementation"] or
                axis == "B" and (prior["passes"], prior["rules"]) != (spec["passes"], spec["rules"])):
                raise ValueError("parent comparison changes both axes")
    unique, seen, compiler_plans = [], set(), set()
    for raw in plans:
        try:
            spec = plan_spec(raw, fixture)
            key = digest([spec, raw.get("parent_id")])
            compiler_plans.add((tuple(spec["passes"]), tuple(spec["rules"])))
        except (TypeError, ValueError):
            key = digest(raw)
        if key not in seen:
            unique.append(raw)
            seen.add(key)
    if axis == "B" and len(compiler_plans) > 1:
        raise ValueError("axis B freezes the compiler plan")
    duplicates = len(plans) - len(unique)
    plans = unique
    rows, cache = [], {}
    deadline = None if replaying else monotonic() + timeout / 1000
    stop = "exhausted" if limit >= len(plans) and not truncated else "candidate_budget"
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for start in range(0, min(limit,len(plans)), workers):
            if deadline is not None and monotonic() >= deadline:
                break
            group = plans[start:min(start+workers,limit)]
            batch = list(pool.map(lambda p: compile_row(p, fixture, sources, frozen, trace), group))
            for row in batch:
                if row["compile"]["status"] == "passed":
                    artifact = row["artifact"]
                    key = identity, artifact["sha256"]
                    if key not in cache:
                        script = bytes.fromhex(artifact["hex"])
                        test = fixture.check(script)
                        if spend:
                            receipt = ((check_spends(fixture, script, attribution=True) if attribution else check_spends(fixture, script))
                                       if test["status"] == "passed" else {"status": "not_run"})
                            local = "caller_status" if call_site else "formula_status"
                            test = {**test, local: test["status"], "spend": receipt,
                                    "status": "passed" if receipt["status"] == "passed" else "failed"}
                        cache[key] = test
                    row["test"] = cache[key]
                rows.append(row)
    if deadline is not None and monotonic() >= deadline:
        stop = "time_budget"
    verified = [r for r in rows if r["test"]["status"] == "passed"]
    baseline = matching_baseline(axis, fixture, verified, parents, previous)
    base_size = baseline["bytes"] if baseline else None

    def path_bytes(row):
        return row["test"]["spend"]["max_bytes"]["path_bytes"]

    base_path = baseline.get("path_bytes") if spend and baseline else None
    reference_row = next((item for item in chain(verified, parents.values())
                          if baseline and item["id"] == baseline["id"]), None)
    reference_cases = ({case["attribution"]["case_id"]: case["attribution"]
                        for case in reference_row["test"]["spend"]["cases"] if "attribution" in case}
                       if attribution and reference_row else {})
    for row in verified:
        size = row["artifact"]["bytes"]
        parent = parents.get(row["requested"].get("parent_id"))
        row["delta"] = {"baseline_bytes": size-base_size if base_size is not None else None,
                        "parent_bytes": size-parent["artifact"]["bytes"] if parent else None}
        spec = row["applied"]
        row["metrics"] = {"script_bytes": size, "compile_ns": row["compile"]["elapsed_ns"],
                          "main_peak_items": row["test"]["main_peak_items"], "alt_peak_items": row["test"]["alt_peak_items"],
                          "transaction_bytes": {"status":"not_measured"}, "caller_bytes":{"status":"not_measured"}}
        if "peak_payload_bytes" in row["test"]:
            row["metrics"]["peak_payload_bytes"] = row["test"]["peak_payload_bytes"]
        if payload_limit is not None:
            observed = row["metrics"].get("peak_payload_bytes")
            reason = ("payload_unmeasured" if observed is None else
                      "payload_budget_exceeded" if observed > payload_limit else None)
            row["selection"] = {"eligible": reason is None, "reason": reason}
        if spend:
            row["metrics"].update(row["test"]["spend"]["max_bytes"])
            row["metrics"]["caller_bytes"] = row["metrics"]["lock_script_bytes"]
            row["metrics"]["spend_stack_peaks"] = {"status": "not_measured"}
            row["delta"]["baseline_path_bytes"] = path_bytes(row) - base_path if base_path is not None else None
            row["delta"]["parent_path_bytes"] = path_bytes(row) - path_bytes(parent) if parent else None
        if attribution:
            row["attribution_comparison"] = [
                {"case_id": case["attribution"]["case_id"],
                 **compare_attribution(case["attribution"], reference_cases.get(case["attribution"]["case_id"]))}
                for case in row["test"]["spend"]["cases"]]
        if parent:
            row["delta"]["parent_main_peak_items"] = row["test"]["main_peak_items"] - parent["test"]["main_peak_items"]
            row["delta"]["parent_alt_peak_items"] = row["test"]["alt_peak_items"] - parent["test"]["alt_peak_items"]
            row["delta"]["parent_compile_ns_observed"] = row["compile"]["elapsed_ns"] - parent["compile"]["elapsed_ns"]
        row["next"] = []
        if axis == "A" and "stack" in spec["passes"] and "search" not in spec["passes"]:
            row["next"].append({**spec, "passes": spec["passes"]+["search"], "parent_id":row["id"]})
    primary_cost = "path_bytes" if spend else "script_bytes"

    def rank(row):
        spec = row["applied"]
        size = path_bytes(row) if spend else row["artifact"]["bytes"]
        return size, len(spec["passes"]) + len(spec["rules"]) + len(spec.get("bindings", ())), row["id"]

    eligible = [row for row in verified if selectable(row)]
    order = sorted(eligible, key=rank)
    frontier_costs = [primary_cost, "main_peak_items", "alt_peak_items"]
    if eligible and all("peak_payload_bytes" in row["metrics"] for row in eligible):
        frontier_costs.append("peak_payload_bytes")
    frontier_costs.append("compile_ns")

    def costs(row):
        return tuple(row["metrics"][name] for name in frontier_costs)
    frontier = []
    for row in eligible:
        current = costs(row)
        if not any(costs(other) != current and all(a <= b for a,b in zip(costs(other), current))
                   for other in eligible):
            frontier.append(row["id"])
    incumbents = [row for row in parents.values() if selectable(row)] + eligible
    winner = min(incumbents, key=rank)["id"] if incumbents else None
    # Replays fix the exact admitted sequence, independent of the original wall-clock cutoff.
    replay = {"fixture": fixture.name, "plans": [r["requested"] for r in rows], "axis": axis, "trace": trace,
              "workers": 1, "time_ms": 300_000, "snapshot": identity}
    if previous:
        replay["parent_run"] = previous["run_id"]
    if spend:
        replay["evaluation"] = evaluation
    if payload_limit is not None:
        replay["max_payload_bytes"] = payload_limit
    if attribution:
        replay["attribution"] = True
    tie_break = "fewer explicit bindings" if call_site else "fewer passes and ordered rules"
    scope = "maximum fixture funding plus spend bytes" if spend else "fixture script bytes"
    if payload_limit is not None:
        scope += " within the observed payload budget"
    report = {"schema": SCHEMA, "snapshot": identity, "frozen": frozen, "request": replay, "candidates": rows,
              "baseline": baseline, "baseline_bytes": base_size, "ranking": [r["id"] for r in order],
              **({"baseline_path_bytes": base_path} if spend else {}),
              "ranking_scope": f"{scope}, then {tie_break}",
              "winner_including_parents": winner, "observed_frontier": frontier, "frontier_costs": frontier_costs,
              "requested": request, "deduplicated_plans": duplicates, "stop": stop}
    return {**report, "run_id": report_id(report)}


def next_request(report):
    spend = "spend" in report["frozen"]
    baseline = "baseline_path_bytes" if spend else "baseline_bytes"
    plans = [p for row in report["candidates"] if selectable(row)
             and row["delta"][baseline] is not None and row["delta"][baseline] < 0 for p in row["next"]]
    if not plans:
        return {"stop": "no_improving_expansion"}
    return {"fixture": report["frozen"]["fixture"], "plans": plans[:LIMIT],
            "snapshot": report["snapshot"], "parent_run": report["run_id"],
            **({"max_payload_bytes": report["request"]["max_payload_bytes"]}
               if "max_payload_bytes" in report["request"] else {}),
            **({"trace": True} if report["request"].get("trace") else {}),
            **({"attribution": True} if report["request"].get("attribution") else {}),
            **({"evaluation": "spend"} if spend else {})}


def read(path):
    return json.loads(Path(path).read_text() if path != "-" else sys.stdin.read())


def main(argv=None):
    cli = argparse.ArgumentParser(prog="4thgraph experiment")
    sub = cli.add_subparsers(dest="cmd", required=True)
    sub.add_parser("capabilities")
    for name in ("run","next","replay"):
        parser = sub.add_parser(name)
        parser.add_argument("file", help="JSON file or - for stdin")
        if name != "next":
            parser.add_argument("--parent", help="previous batch's JSON report")
    args = cli.parse_args(argv)
    try:
        if args.cmd == "capabilities":
            result = capabilities()
        elif args.cmd == "next":
            result = next_request(read(args.file))
        else:
            data = read(args.file)
            replaying = args.cmd == "replay"
            result = run(data["request"] if replaying else data, read(args.parent) if args.parent else None,
                         replaying=replaying)
            if replaying and (data["run_id"] != result["run_id"] or data["run_id"] != report_id(data)):
                raise ValueError("replay differs from the recorded baseline, artifacts, verdicts, formula traces, or costs")
        print(json.dumps(result, sort_keys=True))
    except (ImportError, KeyError, ValueError, TypeError, OSError) as exc:
        print(json.dumps({"schema": SCHEMA, "status":"failed", "diagnostic":str(exc)}))
        raise SystemExit(2) from exc
