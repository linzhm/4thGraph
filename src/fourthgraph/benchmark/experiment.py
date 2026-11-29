"""Compile, execute, compare and replay bounded Forth experiments."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from functools import partial
from hashlib import sha256
from itertools import chain, combinations, islice, product
import json
import platform
from time import monotonic, perf_counter_ns

from fourthgraph import PROJECT_VERSION
from fourthgraph.provenance import source_fingerprint
from fourthgraph.bsv.artifacts import describe_script
from fourthgraph.cli.io import read_document
from fourthgraph.compiler.kernels.call_sites import normalize_bindings
from fourthgraph.compiler.formula.search import enumerate_orders
from fourthgraph.compiler.formula.lowering import FORMULA_PASSES, validate_formula_passes
from fourthgraph.compiler.formula.rewrites import MAX_DEPTH, RULES, validate_rules
from fourthgraph.compiler.script.builder import ScriptBuilder
from .attribution import compare as compare_attribution
from .fixtures import CALL_SITE_FIXTURES, FIXTURES, SPEND_FIXTURES
from .spend_fixture import check_spends, spend_profile

SCHEMA = "4thgraph.formula-experiment/1"
PLAN_SCHEMA = "4thgraph.optimization-plan/1"
RANKING = "canonical-plan/1"
LIMIT = 32
WORKERS = 4
TARGET = "bsv-genesis/canonical-bounded-scriptnum"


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
            "evaluations": {"formula": {"default": True},
                            "spend": {"fixtures": tuple(SPEND_FIXTURES), "attribution": True}},
            "selection_limits": {"max_payload_bytes": "observed fixture main plus alternate stack payload"},
            "plan_sets": pass_sets(), "requires": {"search": ["stack"]},
            "ordered_rules": RULES, "max_rule_depth": MAX_DEPTH, "max_candidates": LIMIT, "max_workers": WORKERS,
            "stages": ["formula", "graph", "terminal schedule and emission"], "commands": ["run", "next", "replay", "pin"]}


def freeze(fixture):
    # Include actual implementation files and resolved Forth imports, even for a dirty checkout.
    sources = {key: fixture.source(key) for key in fixture.implementations}
    source = sources[fixture.name]
    builder = (fixture.builder(source) if fixture.name in CALL_SITE_FIXTURES
               else ScriptBuilder(source.decode(), formula_passes=()))
    vectors = list(fixture.vectors())
    frozen = {"schema": SCHEMA, "compiler_version": PROJECT_VERSION, "python": platform.python_version(),
              "fixture": fixture.name, "entry": fixture.entry, "target": TARGET, "engine": "fourthgraph.bsv.evaluate",
              "sources": {k: sha256(v).hexdigest() for k, v in sources.items()},
              "dependencies": [asdict(lib) for lib in builder.library_imports],
              "tool_sha256": source_fingerprint(),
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
    if "attribution_comparison" in row:
        fields += ("attribution_comparison",)
    return {**{key: row.get(key) for key in fields},
            "metrics": {key: value for key, value in row.get("metrics", {}).items() if key != "compile_ns"},
            "delta": {key: value for key, value in row.get("delta", {}).items() if not key.endswith("_ns_observed")},
            "compile": {key: value for key, value in row["compile"].items() if key != "elapsed_ns"}}


def report_id(report):
    request = report["request"]
    identity = [report["snapshot"], request["axis"], request.get("parent_run"), request.get("max_payload_bytes"),
                report["baseline"], report["baseline_bytes"], report.get("baseline_path_bytes"),
                report["ranking"], report["winner_including_parents"], [stable(row) for row in report["candidates"]]]
    if "ranking_policy" in request:
        identity.extend((request["ranking_policy"], report["cost_scope"]))
    if request.get("attribution"):
        identity.append({"attribution": request["attribution"]})
    return digest(identity)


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


def evaluate_candidate(fixture, code, *, spend, call_site, attribution=False):
    test = fixture.check(code)
    if not spend:
        return test
    receipt = check_spends(fixture, code, attribution=attribution) if test["status"] == "passed" else {"status": "not_run"}
    local = "caller_status" if call_site else "formula_status"
    return {**test, local: test["status"], "spend": receipt,
            "status": "passed" if receipt["status"] == "passed" else "failed"}


def evaluate_plans(plans, compile_plan, check, *, workers, deadline):
    """Evaluate artifacts once within this frozen snapshot, retaining every plan."""
    rows, receipts = [], {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for start in range(0, len(plans), workers):
            if deadline is not None and monotonic() >= deadline:
                break
            batch = list(pool.map(compile_plan, plans[start:start + workers]))
            for row in batch:
                if row["compile"]["status"] == "passed":
                    artifact = row["artifact"]
                    key = artifact["sha256"]
                    if key not in receipts:
                        receipts[key] = check(bytes.fromhex(artifact["hex"]))
                    row["test"] = receipts[key]
                rows.append(row)
    return rows


def path_bytes(row):
    return row["test"]["spend"]["max_bytes"]["path_bytes"]


def select_candidates(verified, parents, *, spend, canonical=False):
    """Rank eligible plans by bytes and report the observed cost frontier."""
    primary_cost = "path_bytes" if spend else "script_bytes"

    def rank(row):
        spec = row["applied"]
        size = path_bytes(row) if spend else row["artifact"]["bytes"]
        complexity = len(spec["passes"]) + len(spec["rules"]) + len(spec.get("bindings", ()))
        tie_break = json.dumps(spec, sort_keys=True, separators=(",", ":")) if canonical else row["id"]
        return size, complexity, tie_break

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
    return {"ranking": [row["id"] for row in order], "winner_including_parents": winner,
            "observed_frontier": frontier, "frontier_costs": frontier_costs}


def fixture_for(name):
    if name in CALL_SITE_FIXTURES:
        return CALL_SITE_FIXTURES[name]()
    return FIXTURES[name]


def attribution_enabled(request, spend):
    enabled = request.get("attribution", False)
    if type(enabled) is not bool or (enabled and not spend):
        raise ValueError("attribution must be boolean and requires spend evaluation when enabled")
    return enabled


def run(request, previous=None, *, replaying=False):
    if not isinstance(request, dict) or set(request) - {"fixture","plans","workers","trace","snapshot","parent_run",
                                                        "axis","max_candidates","time_ms","enumerate","depth","terminal",
                                                        "evaluation", "max_payload_bytes", "ranking_policy", "attribution"}:
        raise ValueError("unknown experiment request fields")
    payload_limit = request.get("max_payload_bytes")
    if "max_payload_bytes" in request and (type(payload_limit) is not int or payload_limit < 0):
        raise ValueError("max_payload_bytes must be a nonnegative integer")
    inherited_policy = previous["request"].get("ranking_policy") if previous else None
    ranking_policy = request.get("ranking_policy", inherited_policy if previous or replaying else RANKING)
    if ranking_policy not in (None, RANKING):
        raise ValueError("unknown ranking policy")
    if previous and previous["request"].get("ranking_policy") != ranking_policy:
        raise ValueError("follow-up must keep the parent's ranking policy")
    name = request["fixture"]
    call_site = name in CALL_SITE_FIXTURES
    fixture = fixture_for(name)
    evaluation = request.get("evaluation", "formula")
    if evaluation not in ("formula", "spend"):
        raise ValueError("choose formula or spend evaluation")
    spend = evaluation == "spend"
    attribution = attribution_enabled(request, spend)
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
    deadline = None if replaying else monotonic() + timeout / 1000
    stop = "exhausted" if limit >= len(unique) and not truncated else "candidate_budget"
    compile_plan = partial(compile_row, fixture=fixture, sources=sources, frozen=frozen, trace=trace)
    check = partial(evaluate_candidate, fixture, spend=spend, call_site=call_site, attribution=attribution)
    rows = evaluate_plans(unique[:limit], compile_plan, check, workers=workers, deadline=deadline)
    if deadline is not None and monotonic() >= deadline:
        stop = "time_budget"
    verified = [r for r in rows if r["test"]["status"] == "passed"]
    baseline = matching_baseline(axis, fixture, verified, parents, previous)
    base_size = baseline["bytes"] if baseline else None

    base_path = baseline.get("path_bytes") if spend and baseline else None
    baseline_cases = {}
    if attribution and baseline:
        baseline_row = next((row for row in chain(verified, parents.values()) if row["id"] == baseline["id"]), None)
        if baseline_row:
            for case in baseline_row["test"]["spend"]["cases"]:
                if "attribution" in case:
                    measurement = case["attribution"]
                    baseline_cases[measurement["case_id"]] = measurement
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
            comparisons = []
            for case in row["test"]["spend"]["cases"]:
                measurement = case["attribution"]
                case_id = measurement["case_id"]
                comparisons.append({"case_id": case_id, **compare_attribution(measurement, baseline_cases.get(case_id))})
            row["attribution_comparison"] = comparisons
        if parent:
            row["delta"]["parent_main_peak_items"] = row["test"]["main_peak_items"] - parent["test"]["main_peak_items"]
            row["delta"]["parent_alt_peak_items"] = row["test"]["alt_peak_items"] - parent["test"]["alt_peak_items"]
            row["delta"]["parent_compile_ns_observed"] = row["compile"]["elapsed_ns"] - parent["compile"]["elapsed_ns"]
        row["next"] = []
        if axis == "A" and "stack" in spec["passes"] and "search" not in spec["passes"]:
            row["next"].append({**spec, "passes": spec["passes"]+["search"], "parent_id":row["id"]})
    selection = select_candidates(verified, parents, spend=spend, canonical=ranking_policy == RANKING)
    # Replays fix the exact admitted sequence, independent of the original wall-clock cutoff.
    replay = {"fixture": fixture.name, "plans": [r["requested"] for r in rows], "axis": axis, "trace": trace,
              "workers": 1, "time_ms": 300_000, "snapshot": identity}
    if ranking_policy is not None:
        replay["ranking_policy"] = ranking_policy
    if previous:
        replay["parent_run"] = previous["run_id"]
    if spend:
        replay["evaluation"] = evaluation
    if attribution:
        replay["attribution"] = True
    if payload_limit is not None:
        replay["max_payload_bytes"] = payload_limit
    tie_break = "fewer explicit bindings" if call_site else "fewer passes and ordered rules"
    scope = "maximum fixture funding plus spend bytes" if spend else "fixture script bytes"
    if payload_limit is not None:
        scope += " within the observed payload budget"
    report = {"schema": SCHEMA, "snapshot": identity, "frozen": frozen, "request": replay, "candidates": rows,
              "baseline": baseline, "baseline_bytes": base_size, "ranking": selection["ranking"],
              **({"baseline_path_bytes": base_path} if spend else {}),
              "ranking_scope": f"{scope}, then {tie_break}",
              "winner_including_parents": selection["winner_including_parents"],
              "observed_frontier": selection["observed_frontier"], "frontier_costs": selection["frontier_costs"],
              "requested": request, "deduplicated_plans": duplicates, "stop": stop}
    if ranking_policy is not None:
        report["cost_scope"] = cost_scope(spend)
    return {**report, "run_id": report_id(report)}


def cost_scope(spend):
    return {"size": {"scope": "funding-and-spend" if spend else "script", "basis": "measured", "unit": "bytes"},
            "stack_payload": {"scope": "fixture-main-and-alternate", "basis": "observed", "unit": "bytes"}}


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
            **({"ranking_policy": report["request"]["ranking_policy"]}
               if "ranking_policy" in report["request"] else {}),
            **({"trace": True} if report["request"].get("trace") else {}),
            **({"attribution": True} if report["request"].get("attribution") else {}),
            **({"evaluation": "spend"} if spend else {})}


def _compile_fixed(fixture_name, requested, snapshot, *, trace, spend):
    fixture = fixture_for(fixture_name)
    frozen, sources = freeze(fixture)
    if spend:
        frozen["spend"] = spend_profile(fixture)
    if digest(frozen) != snapshot:
        raise ValueError("fixed plan snapshot differs from the compiler, source, dependencies or evaluation context")
    row = compile_row(requested, fixture, sources, frozen, trace)
    if row["compile"]["status"] != "passed":
        raise ValueError(row["compile"]["diagnostic"])
    return fixture, frozen, row


def pin_candidate(report, candidate):
    if report["schema"] != SCHEMA or report["run_id"] != report_id(report):
        raise ValueError("experiment report identity differs")
    selected = next((row for row in report["candidates"] if row.get("id") == candidate), None)
    if selected is None or not selectable(selected):
        raise ValueError("pin requires a verified, eligible candidate from this report")
    request = report["request"]
    spend = request.get("evaluation") == "spend"
    attribution = attribution_enabled(request, spend)
    fixture, frozen, replayed = _compile_fixed(request["fixture"], selected["requested"], report["snapshot"],
                                               trace=request["trace"], spend=spend)
    for field in ("id", "applied", "artifact", "trace"):
        if replayed.get(field) != selected.get(field):
            # JSON round-trips turn tuples into arrays.
            if digest(replayed.get(field)) != digest(selected.get(field)):
                raise ValueError(f"fixed candidate {field} differs from the report")
    test = evaluate_candidate(fixture, bytes.fromhex(replayed["artifact"]["hex"]), spend=spend,
                              call_site=fixture.name in CALL_SITE_FIXTURES, attribution=attribution)
    if test["status"] != "passed" or digest(test) != digest(selected["test"]):
        raise ValueError("fixed candidate did not reproduce its acceptance receipt")
    budget = request.get("max_payload_bytes")
    observed = test.get("peak_payload_bytes")
    if budget is not None and (observed is None or observed > budget):
        raise ValueError("fixed candidate does not meet its observed payload budget")
    plan = {"schema": PLAN_SCHEMA, "fixture": fixture.name, "entry": fixture.entry, "snapshot": report["snapshot"],
            "frozen": frozen, "requested": selected["requested"], "applied": selected["applied"],
            "expected": {key: replayed["artifact"][key] for key in ("sha256", "bytes")}, "trace": request["trace"],
            "evidence": {"report": report["run_id"], "candidate": candidate, "receipt_sha256": digest(test),
                         "engine": frozen.get("spend", frozen["engine"]), "cost_scope": cost_scope(spend)}}
    if budget is not None:
        plan["evidence"]["max_payload_bytes"] = budget
    return {**plan, "plan_sha256": digest(plan)}


def build_pinned_plan(plan):
    from fourthgraph.compiler.api import BUILD_SCHEMA, artifact_result

    try:
        if not isinstance(plan, dict) or plan.get("schema") != PLAN_SCHEMA:
            raise ValueError(f"expected a {PLAN_SCHEMA} plan")
        if plan["plan_sha256"] != digest({key: value for key, value in plan.items() if key != "plan_sha256"}):
            raise ValueError("fixed plan digest differs")
        if type(plan["trace"]) is not bool:
            raise ValueError("fixed plan trace must be boolean")
        fixture, frozen, row = _compile_fixed(plan["fixture"], plan["requested"], plan["snapshot"],
                                              trace=plan["trace"], spend="spend" in plan["frozen"])
        if (digest(frozen) != digest(plan["frozen"]) or plan["entry"] != fixture.entry
                or row["applied"] != plan["applied"] or row["id"] != plan["evidence"]["candidate"]):
            raise ValueError("fixed plan inputs differ")
        if any(row["artifact"][key] != plan["expected"][key] for key in ("sha256", "bytes")):
            raise ValueError("fixed plan emitted different Script bytes")
    except (KeyError, TypeError) as error:
        raise ValueError("invalid fixed optimizer plan") from error
    result = {"schema": BUILD_SCHEMA, "status": "passed", "kind": "experiment", "entry": fixture.entry,
              "compiler_version": PROJECT_VERSION, "source_sha256": row["source_sha256"],
              "libraries": frozen["dependencies"], "plan_sha256": plan["plan_sha256"],
              "artifact": artifact_result(bytes.fromhex(row["artifact"]["hex"])),
              "details": row["compile"]["lowering"]}
    if "trace" in row:
        result["trace"] = row["trace"]
    return result


def read(path):
    document, _ = read_document(path)
    return document


def main(argv=None):
    cli = argparse.ArgumentParser(prog="4thgraph experiment")
    sub = cli.add_subparsers(dest="cmd", required=True)
    sub.add_parser("capabilities")
    for name in ("run","next","replay"):
        parser = sub.add_parser(name)
        parser.add_argument("file", help="JSON file or - for stdin")
        if name != "next":
            parser.add_argument("--parent", help="previous batch's JSON report")
    pin = sub.add_parser("pin", help="export one rechecked, eligible candidate as a fixed build plan")
    pin.add_argument("file", help="JSON report file or - for stdin")
    pin.add_argument("--candidate", required=True)
    args = cli.parse_args(argv)
    try:
        if args.cmd == "capabilities":
            result = capabilities()
        elif args.cmd == "next":
            result = next_request(read(args.file))
        elif args.cmd == "pin":
            result = pin_candidate(read(args.file), args.candidate)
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
