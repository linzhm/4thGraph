"""Replay archived ColorRoot and STAS inputs and recompute transaction costs."""

import argparse
from hashlib import sha256
import json
import lzma
from pathlib import Path
from time import perf_counter_ns

from fourthgraph.benchmark.validation import ACTIVATION_HEIGHT, chain_verdict, timed
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.native_payments import p2pkh_lock
from projects.coloroot.protocol.spend import UTXO
from fourthgraph.bsv.transaction import Outpoint, Transaction

from contract import BATCH_SLOTS, BatchSettlementPolicy, make_batch_policy, open_token_lock
from lineage import load_policy
from lineage_inclusion import verify_lineage_inclusion
from lineage_relay import SERIES_HOPS, anchored_headers, load_headers, plans
from settlement_receipt import SettlementVerifier, make_receipt


PROJECT = Path(__file__).resolve().parents[2]
LEGACY = PROJECT / "versions/v0.1.1"
BATCH = PROJECT / "versions/v0.1.3"
SERIES = PROJECT / "versions/v0.1.4"
STAS = PROJECT / "experiments/raw-graph/evidence/stas.json.xz"
STAS_SETTLEMENT = {"issuance": "issuance", "full": "payment", "respend": "respend", "split": "split",
                   "left-parent": "left", "right-parent": "right", "merge": "merge"}
STAS_EXTRA_COLORED = {"foreign-issuance": [10_000], "foreign-split": [6_000, 4_000], "foreign-right": [6_000],
                      "foreign-pool": [10_000], **{f"depth-{hop}": [10_000] for hop in range(1, 5)}}
STAS_FIXTURE_REVISIONS = {
    "rust_sdk_commit": "825a8240063724deb2d2255bb979a5a553db490f",
    "script_template_commit": "38b334f988c600865a0b45804fc7cc18a54f6dd9",
    "engine_version": "0.0.9",
    "engine_sha256": "80b9345629e4f2cd2b6923b6953366361623f917608ed9e12ec0fd623b939254",
}
STAS_ISSUANCE_TXIDS = {
    "issuance": "6afea1dfaba4db51f1a1028de77f34aa98153eb005c1ae91b1148b6ad229e3c5",
    "foreign-issuance": "3d820539e91e1762af4514df2f4841add77f31454fdf59d590cff8ff9810eb78",
}
COLORED = {"issuance": [10_000], "payment": [10_000], "respend": [10_000], "split": [4_000, 6_000],
           "left": [4_000], "right": [6_000], "merge": [10_000]}
SERIES_COLORED = {label: [10_000] for label in ("issuance", "payment", "respend", *SERIES_HOPS)}


def _load(path: Path) -> dict:
    if path.suffix == ".xz":
        with lzma.open(path, "rt", encoding="utf-8") as raw:
            return json.load(raw)
    return json.loads(path.read_bytes())


def _decode(index: dict) -> dict[str, Transaction]:
    transactions = {}
    for txid, raw in index.items():
        tx = Transaction.parse(bytes.fromhex(raw))
        if tx.txid() != txid:
            raise ValueError(f"archived raw transaction differs from indexed txid {txid}")
        transactions[txid] = tx
    return transactions


def _metrics(label, tx, recorded, parents, replay, expected, samples):
    previous = [parent.outputs[vin.vout] for parent, vin in zip(parents, tx.inputs, strict=True)]
    current_size = len(tx.serialize())
    distinct_parents = {vin.txid: parent for vin, parent in zip(tx.inputs, parents, strict=True)}
    parent_size = sum(len(parent.serialize()) for parent in distinct_parents.values())
    verdict, elapsed = timed(replay, samples if expected else 0)
    if verdict is not expected:
        raise ValueError(f"{label}: independently replayed script verdict differs from the archive")
    result = {
        "txid": tx.txid(), "transaction_bytes": current_size,
        "fee_sats": sum(item.value for item in previous) - sum(item.value for item in tx.outputs),
        "input_scripts": [len(vin.script) for vin in tx.inputs], "output_scripts": [len(out.script) for out in tx.outputs],
        "input_values_sats": [out.value for out in previous], "output_values_sats": [out.value for out in tx.outputs],
        "previous_lock_scripts": [len(item.script) for item in previous], "script_accepted": verdict,
        "elapsed_median_ms": elapsed,
        "script_replay_raw": {"bytes": current_size + parent_size, "direct_previous_bytes": parent_size,
                              "distinct_direct_previous_transactions": len(distinct_parents)},
    }
    pairs = [("bytes", result["transaction_bytes"]), ("fee_sats", result["fee_sats"]),
             ("unlock_bytes", result["input_scripts"]), ("output_lock_bytes", result["output_scripts"]),
             ("prev_lock_bytes", result["previous_lock_scripts"]),
             ("inputs", [Outpoint(vin.txid, vin.vout).text() for vin in tx.inputs]),
             ("vin", [Outpoint(vin.txid, vin.vout).text() for vin in tx.inputs]),
             ("vout", [Outpoint(tx.txid_wire(), vout).text() for vout in range(len(tx.outputs))]),
             ("output_sats", result["output_values_sats"]), ("outputs_sats", result["output_values_sats"])]
    for field, actual in pairs:
        if field in recorded and recorded[field] != actual:
            raise ValueError(f"{label}: archived {field} differs from the exact wire value")
    return result


def _preparations(items) -> dict:
    return {"count": len(items), "transaction_bytes": sum(row["transaction_bytes"] for row in items),
            "fee_sats": sum(row["fee_sats"] for row in items)}


def _at_heights(tx, parents, heights, spend_height) -> bool:
    distinct = tuple({parent.txid(): parent for parent in parents}.values())
    try:
        validate_at_heights(tx, distinct, spend_height=spend_height, activation_height=ACTIVATION_HEIGHT,
                            utxo_heights=heights)
    except (ValueError, RuntimeError):
        return False
    return True


def audit_colorroot(archive: Path, header_pins: Path, *, samples: int = 0, snarkjs: Path | None = None,
                    series: bool = False) -> dict:
    """Verify archived ColorRoot spends under the recorded heights of a pinned chain."""
    report = _load(archive / "regtest.json")
    cases = report["cases"]
    colored = SERIES_COLORED if series else COLORED
    if not colored.keys() <= cases.keys():
        raise ValueError("archived ColorRoot lifecycle is incomplete")
    transactions = _decode(_load(archive / "transactions.json.xz"))
    profile_path = archive / "settlement-profile.json"
    profile = _load(profile_path)
    policy = load_policy(profile_path)
    pins = load_headers(header_pins)
    active = anchored_headers(archive, pins)
    heights = {}
    for label, row in cases.items():
        inclusion = row.get("inclusion")
        if inclusion is None and (label in colored or label.startswith("prepare-")):
            raise ValueError(f"{label}: missing archived inclusion under the locally pinned chain")
        if inclusion is not None:
            tx = transactions[row["txid"]]
            verify_lineage_inclusion(tx.serialize(), Outpoint(tx.txid_wire(), 0), inclusion, active.get)
            heights[tx.txid()] = inclusion["height"]
    plans(archive, policy, active, SERIES_HOPS[-1] if series else "merge")

    lock = None
    if isinstance(policy, BatchSettlementPolicy):
        lock = lzma.decompress((archive / "verifier.script.xz").read_bytes())
        funding_txid = policy.verifier_funding_txid[::-1].hex()
        if funding_txid not in heights:
            raise ValueError("approved batch funding is missing from the pinned archive")
        if make_batch_policy(policy.anchor, policy.rule_id, transactions[funding_txid], lock) != policy:
            raise ValueError("archived batch outputs differ from the locally approved verifier")

    verifier = None
    if snarkjs is not None:
        verifier = SettlementVerifier(policy, bytes.fromhex(profile["companion_script_code"]),
                                      archive / "test-only-vk.json", profile["verification_key_sha256"],
                                      snarkjs, batch_verifier_lock=lock)
    proofs = _load(archive / "proofs.json")
    if proofs.keys() != colored.keys() - {"issuance"}:
        raise ValueError("archived current-spend proof set does not match the lifecycle")
    results = {}
    unresolvable = []
    consumed = set()
    for label, recorded in cases.items():
        tx = transactions[recorded["txid"]]
        previous_ids = [vin.txid[::-1].hex() for vin in tx.inputs]
        if any(parent not in heights for parent in previous_ids):
            if "chain_gang" in recorded or label in colored or label.startswith("prepare-"):
                raise ValueError(f"{label}: missing authenticated direct parent")
            unresolvable.append(label)
            continue
        parents = tuple(transactions[key] for key in previous_ids)
        utxo_heights = tuple(heights[key] for key in previous_ids)
        height = heights.get(tx.txid(), max(utxo_heights) + 1)
        expected = recorded.get("chain_gang", "accepted") == "accepted"
        row = _metrics(label, tx, recorded, parents, lambda: _at_heights(tx, parents, utxo_heights, height),
                       expected, samples)
        row["archived_inclusion_height"] = heights.get(tx.txid())
        if label in colored:
            tokens = [(i, token) for i, output in enumerate(tx.outputs)
                      if (token := open_token_lock(policy, output)) is not None]
            row["colored_outputs_sats"] = [token.sats for _, token in tokens]
            if row["colored_outputs_sats"] != colored[label]:
                raise ValueError(f"{label}: colored amount differs from the comparison fixture")
            if label in proofs:
                vin = tx.inputs[-1]
                companion = UTXO(parents[-1], vin.vout)
                if lock is not None:
                    if not policy.approves_verifier(companion.outpoint) or vin.vout in consumed:
                        raise ValueError(f"{label}: invalid or repeated approved batch slot")
                    consumed.add(vin.vout)
                output_receipts = []
                proof_elapsed = []
                for vout, token in tokens:
                    document = make_receipt(tx, vout, companion, proofs[label], include_companion_parent=lock is None)
                    output_receipts.append(len((json.dumps(document, indent=2, sort_keys=True) + "\n").encode()))
                    if verifier is not None:
                        start = perf_counter_ns()
                        verifier.verify(document, expected_outpoint=Outpoint(tx.txid_wire(), vout),
                                        expected_sats=token.sats, expected_owner=token.owner_key)
                        proof_elapsed.append((perf_counter_ns() - start) / 1_000_000)
                row["settlement_receipt_json_bytes"] = output_receipts
                row["current_spend_groth16"] = "verified" if verifier is not None else "not_run"
                if proof_elapsed:
                    row["current_spend_verify_ms"] = proof_elapsed
        results[label] = row
    result = {
        "scope": "archived regtest inclusion under locally pinned headers and independent input Script replay",
        "archived_bsv_node_version": report["bsv_node_version"],
        "archived_pin_height": max(pins), "confirmed_cases": len(heights),
        "script_replay_missing_parent": unresolvable, "cases": results,
        "preparations": _preparations([row for label, row in results.items() if label.startswith("prepare-")]),
    }
    if lock is not None:
        result["verifier_slots"] = {
            "scope": "batch slot spends confirmed on the pinned archived chain",
            "funded": BATCH_SLOTS, "consumed": len(consumed), "remaining": BATCH_SLOTS - len(consumed),
        }
    return result


def _fixture_stas_template(report):
    engine = bytes.fromhex(report["engine_hex"])
    issuer = bytes.fromhex(report["issuer_pkh"])
    if sha256(engine).hexdigest() != STAS_FIXTURE_REVISIONS["engine_sha256"] or len(issuer) != 20:
        raise ValueError("STAS fixture template differs from the pinned SDK and issuer format")
    # The fixed fixture is plain, divisible STAS with an empty action field,
    # a single redemption PKH and a zero flag. Only the owner PKH varies.
    return b"\x00" + engine + b"\x14" + issuer + b"\x01\x00"


def _fixture_stas_output(output, template):
    return output.script[:1] == b"\x14" and output.script[21:] == template


def _fixture_parent_output(transactions, point):
    tx = transactions.get(point.txid[::-1].hex())
    if tx is None or not 0 <= point.vout < len(tx.outputs):
        raise ValueError(f"STAS fixture cannot open actual outpoint {point.text()}")
    return tx.outputs[point.vout]


def _fixture_stas_parents(tx, transactions, template):
    colored = []
    ordinary = 0
    for vin in tx.inputs:
        point = Outpoint(vin.txid, vin.vout)
        prev = _fixture_parent_output(transactions, point)
        if _fixture_stas_output(prev, template):
            colored.append(point)
        elif len(prev.script) == 25 and prev.script == p2pkh_lock(prev.script[3:23]):
            ordinary += 1
        else:
            raise ValueError(f"unexpected input template in STAS fixture {tx.txid()}")
    if not 1 <= len(colored) <= 2 or ordinary != 1 or len(set(colored)) != len(colored):
        raise ValueError(f"unexpected input roles in STAS fixture {tx.txid()}")
    return colored


def _fixture_stas_history(points, transactions, issuances, template):
    pending = list(points)
    seen = set()
    distinct = {}
    roots = set()
    while pending:
        point = pending.pop()
        if point in seen:
            continue
        prev = _fixture_parent_output(transactions, point)
        if not _fixture_stas_output(prev, template):
            raise ValueError(f"STAS fixture history expected a token at {point.text()}")
        seen.add(point)
        key = point.txid[::-1].hex()
        if point in issuances:
            roots.add(point.text())
        elif key not in distinct:
            pending.extend(_fixture_stas_parents(transactions[key], transactions, template))
        distinct[key] = transactions[key]
    if not roots:
        raise ValueError("STAS fixture history did not reach a pinned issuance")
    return {"bytes": sum(len(tx.serialize()) for tx in distinct.values()), "transactions": len(distinct),
            "issuance_outpoints": sorted(roots)}


def audit_stas(path: Path, *, samples: int = 0) -> dict:
    """Replay the fixed STAS SDK archive in its synthetic BSV script context."""
    report = _load(path)
    transactions = _decode(report["transactions"])
    template = _fixture_stas_template(report)
    expected_colored = {label: COLORED[case] for label, case in STAS_SETTLEMENT.items()} | STAS_EXTRA_COLORED
    if (not expected_colored.keys() <= report["cases"].keys()
            or any(report["cases"][label]["txid"] != txid for label, txid in STAS_ISSUANCE_TXIDS.items())):
        raise ValueError("STAS history comparison requires the fixed lifecycle and issuance outpoints")
    issuances = {Outpoint(bytes.fromhex(txid)[::-1], 0) for txid in STAS_ISSUANCE_TXIDS.values()}
    results = {}
    for label, recorded in report["cases"].items():
        tx = transactions[recorded["txid"]]
        parents = tuple(transactions[vin.txid[::-1].hex()] for vin in tx.inputs)
        row = _metrics(label, tx, recorded, parents, lambda: chain_verdict(tx, parents), recorded["chain_gang"], samples)
        if label in expected_colored:
            if not row["script_accepted"]:
                raise ValueError(f"{label}: STAS history comparison requires an accepted Script replay")
            outputs = [(index, out.value) for index, out in enumerate(tx.outputs) if _fixture_stas_output(out, template)]
            points = (Outpoint(tx.txid_wire(), index) for index, _ in outputs)
            row["colored_history_raw"] = _fixture_stas_history(points, transactions, issuances, template)
            row["colored_outputs_sats"] = [sats for _, sats in outputs]
            if row["colored_outputs_sats"] != expected_colored[label]:
                raise ValueError(f"{label}: STAS output amount differs from the comparison fixture")
        results[STAS_SETTLEMENT.get(label, label)] = row
    substituted_outputs = []
    pool_checks = {}
    for label in ("merge", "foreign-pool"):
        tx = transactions[report["cases"][label]["txid"]]
        if len(tx.inputs) != 3:
            raise ValueError("expected two STAS token inputs and the ordinary funding input")
        roots = []
        for parent in _fixture_stas_parents(tx, transactions, template):
            root, = _fixture_stas_history((parent,), transactions, issuances, template)["issuance_outpoints"]
            roots.append(root)
        if len(roots) != 2:
            raise ValueError("expected two STAS token parents in the merge fixture")
        if (roots[0] == roots[1]) != (label == "merge"):
            raise ValueError("STAS issuance-pool comparison differs from the expected fixture")
        pool_checks[label] = {"input_issuances": roots, "same_issuance_pool": roots[0] == roots[1],
                              "input_scripts_accepted": results[label]["script_accepted"]}
        right = tx.inputs[1]
        substituted_outputs.append(transactions[right.txid[::-1].hex()].outputs[right.vout])
    if substituted_outputs[0] != substituted_outputs[1]:
        raise ValueError("cross-pool fixture substitutes a different lock or amount")
    return {
        "scope": "pinned STAS SDK synthetic inputs and independent input Script replay",
        "colored_history_scope": "fixed STAS fixture, current raw transaction and distinct colored ancestors "
                                 "through the pinned issuance output(s)",
        "fixture_revisions": STAS_FIXTURE_REVISIONS,
        "cases": results, "preparations": _preparations([results["preparation"]]),
        "fixture_pool_checks": pool_checks,
        "substituted_right_txout_identical": True,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=5, help="script timing samples per accepted transaction")
    parser.add_argument("--snarkjs", type=Path, help="also verify each archived ColorRoot current-spend proof")
    parser.add_argument("--payment-series", action="store_true", help="also replay the five equal-shape CR03 payments")
    args = parser.parse_args()
    if args.samples < 0:
        parser.error("--samples must be nonnegative")
    metadata = chain_metadata()
    if metadata["commit"] != CONTEXT_PIN:
        parser.error(f"expected pinned chain-gang {CONTEXT_PIN}")
    snarkjs = args.snarkjs.resolve() if args.snarkjs else None
    results = {
        "chain_gang": metadata,
        "script_timing_samples": args.samples,
        "timing_scope": "local wall clock; input replay includes parsing and Groth16 verification includes startup",
        "legacy_colorroot": audit_colorroot(LEGACY, PROJECT / "versions/v0.1.2/trusted-regtest-headers.json",
                                            samples=args.samples, snarkjs=snarkjs),
        "batch_colorroot": audit_colorroot(BATCH, BATCH / "trusted-regtest-headers.json",
                                           samples=args.samples, snarkjs=snarkjs),
        "stas": audit_stas(STAS, samples=args.samples),
    }
    if args.payment_series:
        results["five_payment_series"] = audit_colorroot(SERIES, SERIES / "trusted-regtest-headers.json",
                                                        samples=args.samples, snarkjs=snarkjs, series=True)
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
