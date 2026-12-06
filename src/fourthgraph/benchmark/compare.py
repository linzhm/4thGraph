"""Compare 4thGraph builds and optional Script or signed spend fixtures."""

from pathlib import Path
import re
from tempfile import TemporaryDirectory

from fourthgraph.cli.io import read_document
from fourthgraph.compiler.api import BuildRequest, build
from fourthgraph.compiler.comparison import build_artifacts, compare_artifacts


REQUEST_SCHEMA = "4thgraph.compare-request/1"
SCHEMA = "4thgraph.comparison/1"


def _read_request(document, directory):
    fields = {"schema", "baseline", "variants", "spend", "script_test"}
    if not isinstance(document, dict) or document.keys() - fields or document.get("schema") != REQUEST_SCHEMA:
        raise ValueError(f"expected a {REQUEST_SCHEMA} request")
    baseline, variants = document.get("baseline"), document.get("variants")
    if not isinstance(variants, dict) or len(variants) < 2 or not isinstance(baseline, str) or baseline not in variants:
        raise ValueError("choose a baseline from at least two named variants")
    spend = None
    if "spend" in document:
        from fourthgraph.benchmark.compare_spends import validate_spend_spec
        spend = validate_spend_spec(document["spend"])
    script_test = None
    if "script_test" in document:
        from fourthgraph.benchmark.compare_scripts import validate_script_test_spec
        script_test = validate_script_test_spec(document["script_test"])
    names = set()
    parsed = {}
    for name, spec in variants.items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name) or name.casefold() in names:
            raise ValueError(f"invalid or duplicate variant name {name!r}")
        names.add(name.casefold())
        if not isinstance(spec, dict) or spec.keys() - {"build", "options"}:
            raise ValueError(f"invalid variant {name!r}")
        path = spec.get("build")
        options = spec.get("options", {})
        if not isinstance(path, str) or not path.strip() or not isinstance(options, dict):
            raise ValueError(f"variant {name!r} requires a build request path and optional options object")
        if options and spend is None:
            raise ValueError(f"variant {name!r} options require a spend comparison")
        request_doc, source_dir = read_document(directory / path)
        request = BuildRequest.read(request_doc, directory=source_dir)
        if script_test is not None and request.kind not in {"word", "script-builder"}:
            raise ValueError(f"script_test requires word or script-builder builds, got {request.kind!r} for {name!r}")
        parsed[name] = path, request, options
    return baseline, parsed, spend, script_test


def _metric(before, after):
    delta = after - before if before is not None and after is not None else None
    return {"baseline": before, "candidate": after, "delta": delta,
            "percent_change": 100 * delta / before if delta is not None and before else None}


def _spend_deltas(baseline, candidate):
    if baseline.keys() != candidate.keys():
        raise ValueError("variants must cover the same spend cases")
    results = {}
    for label, before in baseline.items():
        after = candidate[label]
        fixture_fields = ("layout", "transaction_version", "sighashes", "fee_fixture_sats", "fixture")
        if any(before[field] != after[field] for field in fixture_fields):
            raise ValueError(f"spend fixture differs for {label}")
        metrics = {
            "transaction_bytes": _metric(before["transaction_bytes"], after["transaction_bytes"]),
            "total_unlock_bytes": _metric(sum(before["unlock_bytes"]), sum(after["unlock_bytes"])),
        }
        for field in ("previous_lock_bytes", "lock_bytes", "unlock_bytes"):
            metrics[field] = [_metric(left, right) for left, right in zip(before[field], after[field], strict=True)]
        for engine in ("chain_gang", "bsv_node"):
            first = before[engine]["median_ms"]
            second = after[engine]["median_ms"]
            if first is not None or second is not None:
                metrics[f"{engine}_median_ms"] = _metric(first, second)
        first, second = before["stack_input_zero"], after["stack_input_zero"]
        if first is not None or second is not None:
            metrics["stack_input_zero"] = {
                field: _metric((first or {}).get(field), (second or {}).get(field))
                for field in ("main_items", "alt_items", "combined_payload_bytes")
            }
        results[label] = metrics
    return results


def compare(document, *, directory=None, output=None):
    """Return a versioned comparison of named builds and matched fixtures.

    Resolve build requests relative to directory. When output is supplied, keep
    each WASM bundle in its own named subdirectory. Measurements are standalone
    and contain no temporary bundle path.
    """
    baseline, variants, spend, script_test = _read_request(
        document, Path.cwd() if directory is None else Path(directory),
    )
    with TemporaryDirectory(prefix="4thgraph-compare-") as temp:
        scratch = Path(temp)
        destination = Path(output).resolve() if output is not None else scratch / "bundles"
        observations = {}
        spend_variants = {}
        scripts = {}
        for name, (path, request, options) in variants.items():
            bundle = destination / name if request.kind == "wasm" else None
            receipt = build(request, output=bundle)
            observation = {key: receipt[key] for key in ("compiler_version", "kind", "entry", "source_sha256")
                           if key in receipt}
            observation.update(build=path, artifacts=build_artifacts(receipt))
            if request.kind == "wasm":
                package = receipt["package"]
                observation.update(sources=package["sources"], script_templates=package.get("script_templates", {}))
                if "wasm_options" in package:
                    observation["wasm_options"] = package["wasm_options"]
            if bundle is not None and output is not None:
                observation["bundle"] = str(bundle)
            if spend is not None:
                observation["spend_options"] = options
            if script_test is not None:
                scripts[name] = bytes.fromhex(receipt["artifact"]["script_hex"])
                observation.update(libraries=receipt["libraries"], build_options=request.options)
            observations[name] = observation
            spend_variants[name] = {"bundle": bundle, "options": options}

        report = {"schema": SCHEMA, "status": "passed", "baseline": baseline, "variants": observations}
        if spend is not None:
            from fourthgraph.benchmark.compare_spends import compare_spends
            context, cases = compare_spends(spend, spend_variants, scratch=scratch)
            report["spend"] = context
            for name, results in cases.items():
                observations[name]["spends"] = results
        if script_test is not None:
            from fourthgraph.benchmark.compare_scripts import compare_scripts
            context, results = compare_scripts(script_test, scripts)
            report["script_test"] = context
            for name, result in results.items():
                observations[name]["script_test"] = result
                if result["status"] == "failed":
                    report["status"] = "failed"

        report["comparisons"] = {}
        reference = observations[baseline]
        for name, observation in observations.items():
            if name == baseline:
                continue
            deltas = {"artifacts": compare_artifacts(reference["artifacts"], observation["artifacts"])}
            if spend is not None:
                deltas["spends"] = _spend_deltas(reference["spends"], observation["spends"])
            report["comparisons"][name] = deltas
        return report
