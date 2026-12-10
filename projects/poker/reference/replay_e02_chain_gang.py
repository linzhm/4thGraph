"""Rebuild the fixed Poker E02 spends from Forth and validate them with chain-gang."""

import argparse
from hashlib import sha256
from importlib.metadata import distribution
import json
from pathlib import Path

from tx_engine import Tx

from replay_e02_forth import (
    PROJECT, PROJECT_VERSION, SOURCE, e02_covenant, fee_covenant, locking_script,
    parse, share_verifier, template_guard, verify_bundle, verify_match,
)
from dleq_spend import push
from setup_race import Spend, check
from verify_evidence import pushes

FIXTURES = PROJECT / "versions" / "e02-forth-regtest"
CHAIN_GANG_REVISION = "275182ce01a39bcfe905ecf199a0905d16c7f896"
# The archived inputs use post-Genesis, pre-Chronicle rules. Keep all fixture
# heights below the synthetic activation threshold.
ACTIVATION_HEIGHT = 1_000_000
EQUAL = ("OP_EQUALVERIFY operands are not equal",)
NUMEQUAL = ("Numbers are not equal",)
SIGNATURE = ("OP_CHECKSIGVERIFY failed", "OP_CHECKSIG NULLFAIL")


def fixture_outputs(entry):
    return tuple((amount, bytes.fromhex(script)) for amount, script in parse(entry)[2])


def match_transaction(candidate, archived, label):
    verify_match(bytes.fromhex(candidate["raw"]), bytes.fromhex(archived["raw"]), label)
    return candidate


def rebuild_fund(report, outputs):
    archived = report["cases"]["fund"]
    parent, index, unlock, sequence = parse(archived)[1][0]
    amount, script = fixture_outputs(report["coinbase"])[index]
    candidate = Spend(parent, index, amount, script, outputs, sequence=sequence)
    # The fixed funding signature remains valid when the emitted bytes agree.
    return match_transaction(candidate.entry(unlock), archived, "Forth Fund")


def e02_transactions(report):
    verify_bundle(report)
    archived = report["cases"]
    fold_event, default_event = map(bytes.fromhex, report["fixture_events_hex"])
    default_outputs = fixture_outputs(archived["default"])
    check([amount for amount, _ in default_outputs] == [40_000, 62_000], "E02 payout amounts")
    refund, _ = fixture_outputs(archived["fold"])
    check(refund[0] == 48_000 and all(script != refund[1] for _, script in default_outputs), "E02 refund")
    default_guard = template_guard(102_000, default_outputs, 105)
    default_lock = locking_script(default_event, default_guard)
    fold_outputs = (refund, (102_000, default_lock))
    fold_guard = template_guard(150_000, fold_outputs, 0)

    vectors = report["dleq"]["vectors"]
    checks, bundles = [], []
    for vector in vectors:
        values = {name: bytes.fromhex(value) for name, value in vector["public_values_le"].items()}
        checks.append(share_verifier(
            bytes.fromhex(vector["context_sha256"]),
            int.from_bytes(values["r"], "little"), int.from_bytes(values["y"], "little"),
        ))
        bundles.append(b"".join(push(values[name]) for name in ("d", "root", "a", "b", "z")))
    fold_lock = locking_script(fold_event, fold_guard, b"".join(checks))
    fund = rebuild_fund(report, ((150_000, fold_lock), *fixture_outputs(archived["fund"])[1:]))
    fold = Spend(fund["txid"], 0, 150_000, fold_guard, fold_outputs, sequence=e02_covenant.SEQUENCE)
    proof = b"".join(reversed(bundles))
    fold_entry = match_transaction(
        fold.entry(e02_covenant.witness(fold, fold_event, proof)), archived["fold"], "Forth Fold",
    )
    default = Spend(
        fold_entry["txid"], 1, 102_000, default_guard, default_outputs, 105, e02_covenant.SEQUENCE,
    )
    default_entry = match_transaction(
        default.entry(e02_covenant.witness(default, default_event)), archived["default"], "Forth Default",
    )

    scenarios = [("fund", fund, 102, ())]
    for index, vector in enumerate(vectors):
        replaced = bundles.copy()
        replaced[index] = bundles[1 if index == 0 else 0]
        wrong_proof = b"".join(reversed(replaced))
        candidate = fold.entry(e02_covenant.witness(fold, fold_event, wrong_proof))
        if index == len(vectors) - 1:
            match_transaction(candidate, archived["fold_with_wrong_final_slot"], "archived wrong-slot Fold")
        scenarios.append((f"fold_with_wrong_slot_{vector['slot']}", candidate, 103, NUMEQUAL))
    scenarios.extend([
        ("fold_with_changed_successor", archived["fold_with_changed_successor"], 103, EQUAL),
        ("fold_with_forged_preimage", archived["fold_with_forged_preimage"], 103, SIGNATURE),
        ("fold", fold_entry, 103, ()),
        ("changed_payee", archived["changed_payee"], 106, EQUAL),
        ("wrong_locktime", archived["wrong_locktime"], 106, EQUAL),
        ("final_sequence", archived["final_sequence"], 106, EQUAL),
        ("default_with_forged_preimage", archived["default_with_forged_preimage"], 106, SIGNATURE),
        ("default", default_entry, 106, ()),
    ])
    results, unspent = replay(report["coinbase"], scenarios)
    check((fold_entry["txid"], 0) in unspent and (fold_entry["txid"], 1) not in unspent,
          "Default must consume only the successor and leave the refund intact")
    return {
        "cases": results,
        "fold_lock_bytes": len(fold_lock),
        "fold_lock_sha256": sha256(fold_lock).hexdigest(),
        "default_lock_bytes": len(default_lock),
        "default_lock_sha256": sha256(default_lock).hexdigest(),
        "dleq_slots": [vector["slot"] for vector in vectors],
        "dleq_witness_bytes": len(proof),
    }


def sponsor_transactions(report):
    archived = report["cases"]
    sponsored = archived["sponsored"]
    _, inputs, _, locktime = parse(sponsored)
    payouts = fixture_outputs(sponsored)
    check([amount for amount, _ in payouts] == [40_000, 62_000], "sponsored payout amounts")
    check(locktime == 0, "sponsored locktime")
    _, event = pushes(inputs[0][2])
    guard = template_guard(102_000, payouts, locktime)
    lock = locking_script(event, guard)
    fund_outputs = ((102_000, lock), *fixture_outputs(archived["fund"])[1:])
    fund = rebuild_fund(report, fund_outputs)
    sponsor_amount, sponsor_script = fund_outputs[1]
    check(sponsor_amount == 4_000, "sponsor input amount")
    state = Spend(fund["txid"], 0, 102_000, guard, payouts, sequence=inputs[0][3])
    sponsor = Spend(fund["txid"], 1, sponsor_amount, sponsor_script, payouts, sequence=inputs[1][3])
    state_preimage, _ = fee_covenant.multi_input((state, sponsor), payouts)
    candidate = fee_covenant.multi_input(
        (state, sponsor), payouts, (push(state_preimage) + push(event), inputs[1][2]),
    )
    match_transaction(candidate, sponsored, "Forth sponsored spend")
    results, _ = replay(report["coinbase"], [
        ("fund", fund, 102, ()),
        ("sponsor_signed_changed_payee", archived["sponsor_signed_changed_payee"], 103, EQUAL),
        ("sponsor_signed_with_forged_preimage", archived["sponsor_signed_with_forged_preimage"], 103, SIGNATURE),
        ("sponsor_signed_extra_change", archived["sponsor_signed_extra_change"], 103, EQUAL),
        ("sponsored", candidate, 103, ()),
    ])
    check(results["sponsored"]["fee_sats"] == 4_000, "fee must come entirely from the sponsor")
    return {"cases": results, "lock_bytes": len(lock), "lock_sha256": sha256(lock).hexdigest()}


def engine_transaction(entry):
    raw = bytes.fromhex(entry["raw"])
    transaction = Tx.parse(raw)
    check(transaction.serialize() == raw, f"chain-gang serialization changed {entry['txid']}")
    return transaction


def replay(root, scenarios):
    root_txid = root["txid"]
    root_outputs = parse(root)[2]
    parents = {root_txid: (engine_transaction(root), 1, root_outputs)}
    available = {(root_txid, index) for index in range(len(root_outputs))}
    results = {}
    for label, entry, height, expected in scenarios:
        _, inputs, outputs, locktime = parse(entry)
        points = [(parent, index) for parent, index, _, _ in inputs]
        check(len(set(points)) == len(points) and set(points) <= available, f"{label}: invalid fixture prevouts")
        prevouts = [(parent, index, parents[parent][1]) for parent, index in points]
        amounts = [parents[parent][2][index][0] for parent, index in points]
        parent_transactions = [parents[parent][0] for parent in dict.fromkeys(parent for parent, _ in points)]
        candidate = engine_transaction(entry)
        result = {
            "txid": entry["txid"], "inputs": points, "input_sats": amounts,
            "outputs_sats": [value for value, _ in outputs],
            "fee_sats": sum(amounts) - sum(value for value, _ in outputs),
            "tx_bytes": len(candidate.serialize()), "height_context": height,
            "locktime": locktime, "sequences": [sequence for _, _, _, sequence in inputs],
        }
        try:
            candidate.validate_with_chronicle_context(
                parent_transactions, height, ACTIVATION_HEIGHT, prevouts, consensus_only=True,
            )
        except ValueError as error:
            accepted_errors = {f"Error evaluating the script `{reason}`" for reason in expected}
            if str(error) not in accepted_errors:
                raise RuntimeError(f"{label}: unexpected chain-gang error: {error}") from error
            result.update(result="REJECT", stage="script", reason=str(error))
        else:
            check(not expected, f"{label}: chain-gang accepted a tampered transaction")
            available.difference_update(points)
            available.update((entry["txid"], index) for index in range(len(outputs)))
            parents[entry["txid"]] = (candidate, height, outputs)
            result.update(result="ACCEPT")
        results[label] = result
    return results, available


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="write an offline JSON replay receipt")
    args = parser.parse_args()
    engine = distribution("tx-engine")
    origin = json.loads(engine.read_text("direct_url.json") or "{}")
    check(origin.get("vcs_info", {}).get("commit_id") == CHAIN_GANG_REVISION, "use the pinned chain-gang build")

    checksums = {}
    fixtures = {}
    for line in (FIXTURES / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split()
        content = (FIXTURES / name).read_bytes()
        check(sha256(content).hexdigest() == digest, f"archived fixture changed: {name}")
        checksums[name] = digest
        fixtures[name] = json.loads(content)
    report = {
        "4thgraph": {
            "version": PROJECT_VERSION,
            "forth_sha256": sha256(SOURCE.read_bytes()).hexdigest(),
            "poker_spend_sha256": sha256(SOURCE.with_name("poker-spend.fth").read_bytes()).hexdigest(),
        },
        "chain_gang": {"version": engine.version, "revision": CHAIN_GANG_REVISION,
                       "consensus_only": True, "chronicle_activation_height": ACTIVATION_HEIGHT},
        "fixture_sha256": checksums,
        "e02": e02_transactions(fixtures["e02-forth.json"]),
        "sponsored_control": sponsor_transactions(fixtures["e02-forth-fees.json"]),
    }
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    for name in ("e02", "sponsored_control"):
        cases = report[name]["cases"]
        accepted = sum(case["result"] == "ACCEPT" for case in cases.values())
        print(f"{name}: {accepted} accepted, {len(cases) - accepted} rejected at the expected script check")


if __name__ == "__main__":
    main()
