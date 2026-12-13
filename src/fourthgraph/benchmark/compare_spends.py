"""Replay the same signed transaction fixtures against each comparison variant."""

from functools import partial
from importlib.util import module_from_spec, spec_from_file_location
from itertools import product
import os
from pathlib import Path
import platform
from statistics import median
import sys
from threading import RLock
from time import perf_counter_ns

from fourthgraph._paths import CHECKOUT
from fourthgraph.benchmark.cases import MODES, batch
from fourthgraph.benchmark.run import PROJECTS
from fourthgraph.benchmark.validation import (
    ACTIVATION_HEIGHT, NODE_FLAGS, SPEND_HEIGHT, UTXO_HEIGHT, Node, chain_metadata, chain_verdict, measure_leg,
)


_ADAPTER_LOCK = RLock()
_NODE_TIMEOUT_US = 50_000


def validate_spend_spec(spec):
    """Validate a spend comparison and return its explicit defaults."""
    if not isinstance(spec, dict) or spec.keys() - {"project", "shapes", "samples", "stack", "engines"}:
        raise ValueError("spends must contain project and optional shapes, samples, stack, and engines")
    project = spec.get("project")
    if not isinstance(project, str) or project not in PROJECTS:
        raise ValueError(f"unknown spend comparison project {project!r}")

    shapes = spec.get("shapes", [[2, 2]])
    if not isinstance(shapes, list) or not shapes or any(
        not isinstance(shape, list) or len(shape) != 2 or any(type(n) is not int or n < 1 for n in shape)
        for shape in shapes
    ):
        raise ValueError("spend shapes must be a nonempty array of positive [inputs, outputs] pairs")
    if len({tuple(shape) for shape in shapes}) != len(shapes):
        raise ValueError("spend shapes must be unique")

    samples = spec.get("samples", 0)
    if type(samples) is not int or samples < 0:
        raise ValueError("spend samples must be a nonnegative integer")
    stack = spec.get("stack", False)
    if type(stack) is not bool:
        raise ValueError("spend stack must be a Boolean")

    engines = spec.get("engines", ["chain_gang"])
    if (not isinstance(engines, list) or "chain_gang" not in engines
            or any(engine not in ("chain_gang", "bsv_node") for engine in engines)
            or len(set(engines)) != len(engines)):
        raise ValueError("spend engines must include chain_gang and may also include bsv_node")
    _project_adapter(project)
    return {"project": project, "shapes": [shape.copy() for shape in shapes], "samples": samples,
            "stack": stack, "engines": engines.copy()}


def _project_adapter(project):
    reference = CHECKOUT / "projects" / project / "reference"
    name = f"_fourthgraph_spend_comparison_{project.replace('-', '_')}"
    with _ADAPTER_LOCK:
        if name in sys.modules:
            return sys.modules[name]
        spec = spec_from_file_location(
            name, reference / "benchmark_adapter.py", submodule_search_locations=[str(reference)],
        )
        adapter = module_from_spec(spec)
        sys.modules[name] = adapter
        try:
            spec.loader.exec_module(adapter)
            if not callable(getattr(adapter, "comparison_templates", None)):
                raise ValueError(f"{project} has no spend comparison adapter")
        except (ImportError, OSError) as error:
            del sys.modules[name]
            raise ValueError(f"{project} has no loadable spend comparison adapter") from error
        except Exception:
            del sys.modules[name]
            raise
        return adapter


def _variant_templates(adapter, variants):
    if not isinstance(variants, dict) or not variants:
        raise ValueError("spend comparisons require named variants")
    templates = {}
    for name, variant in variants.items():
        if (not isinstance(name, str) or not name or not isinstance(variant, dict)
                or variant.keys() - {"bundle", "options"}):
            raise ValueError("each spend variant requires a name and an object")
        bundle, options = variant.get("bundle"), variant.get("options", {})
        if (bundle is not None and not isinstance(bundle, Path)) or not isinstance(options, dict):
            raise ValueError(f"invalid bundle or options for spend variant {name!r}")
        templates[name] = adapter.comparison_templates(bundle, options)
    expected = next(iter(templates.values())).keys()
    if not expected or any(rows.keys() != expected for rows in templates.values()):
        raise ValueError("spend variants must expose the same nonempty set of project templates")
    return templates


def _chain_engine_metadata():
    try:
        from tx_engine import Tx
        if not hasattr(Tx, "parse"):
            raise ImportError("tx-engine is missing transaction validation")
        return chain_metadata()
    except ImportError as error:
        raise ValueError("spend comparisons require an installed chain-gang tx-engine") from error


def _fixture_intent(leg):
    tx = leg.tx
    return {
        "locktime": tx.locktime,
        "input_sequences": [txin.sequence for txin in tx.inputs],
        "previous_output_values_sats": [parent.outputs[txin.vout].value
                                        for txin, parent in zip(tx.inputs, leg.parents, strict=True)],
        "output_values_sats": [output.value for output in tx.outputs],
    }


def _paired_timings(legs, rows, node, samples):
    if not samples:
        return
    verifiers = [("chain_gang", "transaction", chain_verdict)]
    if node:
        verifiers.append(("bsv_node", "inputs", node.verdicts))
    names = list(legs)
    for engine, verdict_field, verify in verifiers:
        series = {name: [] for name in names}
        for sample in range(samples):
            start_index = sample % len(names)
            for name in names[start_index:] + names[:start_index]:
                leg = legs[name]
                start = perf_counter_ns()
                verdict = verify(leg.tx, leg.parents)
                elapsed = (perf_counter_ns() - start) / 1_000_000
                if verdict != rows[name][engine][verdict_field]:
                    raise ValueError(f"{engine} spend verdict changed during timing for {name!r}")
                series[name].append(elapsed)
        for name, values in series.items():
            rows[name][engine].update(median_ms=median(values), samples_ms=values)


def compare_spends(spec, variants, *, scratch):
    """Return shared engine metadata and signed batch observations by variant."""
    spec = validate_spend_spec(spec)
    project = spec["project"]
    engine = _chain_engine_metadata()
    node = None
    if "bsv_node" in spec["engines"]:
        cookie = os.environ.get("REGTEST_COOKIE")
        if not cookie:
            raise ValueError("bsv_node spend comparisons require REGTEST_COOKIE or tools/verify_node.sh")
        node = Node(os.environ.get("REGTEST_URL", "http://127.0.0.1:18443"), cookie)
        node.verdicts = partial(node.verdicts, timeout_us=_NODE_TIMEOUT_US)
    metadata = {
        **spec,
        "python_version": platform.python_version(),
        "chain_gang": engine,
        "bsv_node_version": node.version if node else None,
        "bsv_node_profile": os.environ.get("SCRIPT_LAB_REGTEST_PROFILE") if node else None,
        "sighashes": [f"{mode:02x}" for mode in MODES],
        "context": {"spend_height": SPEND_HEIGHT, "activation_height": ACTIVATION_HEIGHT,
                    "utxo_height": UTXO_HEIGHT, "node_flags": NODE_FLAGS if node else None,
                    "node_timeout_us": _NODE_TIMEOUT_US if node else None},
        "fixture": "Deterministic signed batches with a rejected stale-locktime control",
        "timing": {"unit": "ms", "order": "rotating variant order within each case and engine"},
    }

    templates = _variant_templates(_project_adapter(project), variants)
    work = {name: Path(scratch) / str(index) for index, name in enumerate(templates)}
    for path in work.values():
        path.mkdir(parents=True, exist_ok=True)
    observations = {name: {} for name in templates}
    for template_id in sorted(next(iter(templates.values()))):
        for mode, (inputs, outputs) in product(MODES, spec["shapes"]):
            label = f"{project}/{template_id}/{mode:02x}/batch/{inputs}x{outputs}"
            legs, rows = {}, {}
            for name, entries in templates.items():
                template = entries[template_id]
                if template.deferred and outputs not in (inputs, inputs + 1):
                    raise ValueError(f"invalid deferred spend shape {inputs}x{outputs} for {template_id}")
                leg = batch(template, mode, (inputs, outputs), label, work[name])
                legs[name] = leg
                rows[name] = measure_leg(leg, node, profile_stack=spec["stack"], check_control=True)
                rows[name]["fixture"] = _fixture_intent(leg)
                observations[name][label] = rows[name]
            _paired_timings(legs, rows, node, spec["samples"])
    return metadata, observations
