"""Replay bound B-compact statements and exercise a proposed Origin marker off chain.

The marker model represents output records only. It never signs, serializes or
submits a candidate transaction and uses SHA-256 as a stand-in for the still
undecided shared Script/circuit commitment.
"""

import argparse
from dataclasses import dataclass, replace
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import subprocess
import sys

from fourthgraph.bsv.transaction import Transaction, preimage_forkid
from tx_engine import Context, Script


ANCHOR = "75ffa9899d132520c273dedffde3e927610efdf0e74d704ab07aec25c6bf2a33"
TIP = "7dc118c6e4d8eb8159aa0ba60e7524921433fa941ff82518d30a22eddfdf7a6d"
V_LOCK = "0a0d0254c5af39c8831e55858e9be77aedabb531fa4c186e6fbd129861d4b413"
MARKER_PREFIX = bytes.fromhex("006a28") + b"ORIGIN1\0"
ZERO = bytes(32)


def read_json(path):
    return json.loads(path.read_bytes())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def inspect(archive):
    lane = archive / "b-compact"
    old = json.loads(subprocess.check_output([sys.executable, "-B", archive / "node/replay.py",
                                             "--lane", lane, "--tip", TIP, "--anchor", ANCHOR]))
    lock = (lane / "script/verifier.bin").read_bytes()
    require(sha256(lock).hexdigest() == V_LOCK, "different funded verifier")
    ready = read_json(lane / "script/ready-v.json")
    prefix = lock[:ready["source_and_digest_bytes"]]
    funding_hex = read_json(lane / "node/2to2.json")["transactions"]["verifier_funding"]
    funding = Transaction.parse(bytes.fromhex(funding_hex))
    verifier_output = funding.outputs[0]
    require(verifier_output.script == lock, "funding output does not contain the approved V")
    verifier_vin = 1  # This archive fixes the roles as token, V, fee, token.
    results = {}
    payments = {}
    for case in ("payment", "payment_changed"):
        raw = (lane / "node" / f"{case}.bin").read_bytes()
        tx = Transaction.parse(raw)
        txin = tx.inputs[verifier_vin]
        require(txin.txid == funding.txid_wire() and txin.vout == 0, "unexpected actual V funding outpoint")
        sig = txin.script
        initial = Context(script=Script(sig), tx_version=2)
        require(initial.evaluate_core(quiet=True), "V unlock failed in archive readback")
        stack = initial.get_stack()
        require(stack.size() == 28, "unexpected archived V stack")
        supplied_preimage = bytes(stack[stack.size() - 1])
        # The terminal CODESEPARATOR leaves the single OP_CHECKSIG as scriptCode.
        expected_preimage = preimage_forkid(tx, verifier_vin, verifier_output.value, b"\xac", 0x41)
        require(supplied_preimage == expected_preimage and supplied_preimage[68:104] == txin.outpoint(),
                "V unlock preimage does not match the actual current outpoint and transaction")
        supplied = bytes(stack[stack.size() - 11])
        require(supplied == bytes.fromhex(read_json(lane / "openings" / f"{case}.json")["business"]),
                "signed V stack differs from independent body opening")
        rebuilt = Context(script=Script(sig + prefix), tx_version=2)
        require(rebuilt.evaluate_core(quiet=True), "source/digest projection failed")
        digest = sha256(supplied).digest()
        stack = rebuilt.get_stack()
        require(bytes(stack[stack.size() - 1]) == digest, "V reconstructed a different statement")
        input_rows = [supplied[40+126*i:40+126*(i+1)] for i in range(len(tx.inputs))]
        output_rows = [supplied[922+86*i:922+86*(i+1)] for i in range(len(tx.outputs))]
        require(all(row[:36] == vin.outpoint() for row, vin in zip(input_rows, tx.inputs, strict=True)),
                "wrong ordered input projection")
        require(all(row[1:9] == vout.value.to_bytes(8, "little") and row[9:41] == sha256(vout.script).digest()
                    for row, vout in zip(output_rows, tx.outputs, strict=True)), "wrong ordered output projection")
        results[case] = {"txid": tx.txid(), "signed_bytes": len(raw), "statement_sha256": digest.hex(),
                         "verifier_vin": verifier_vin, "executing_outpoint": f"{funding.txid()}:{txin.vout}",
                         "executing_value_satoshis": verifier_output.value,
                         "forkid_all_preimage_matches_signed_transaction": True,
                         "input_roles": [row[40] for row in input_rows],
                         "output_roles": [row[0] for row in output_rows]}
        payments[case] = tx
    require(results["payment"]["statement_sha256"] != results["payment_changed"]["statement_sha256"],
            "the signed controls should have distinct statements")
    return old, results, payments


@dataclass(frozen=True)
class Output:
    satoshis: int
    script: bytes

    def opening(self):
        return self.satoshis, self.script.hex()


def output_model(tx):
    return tuple(Output(output.value, output.script) for output in tx.outputs)


def statement_digest(projection, outputs, marker_index):
    require(marker_index == len(outputs) - 1, "marker must be the final output in this profile")
    marked = [i for i, o in enumerate(outputs) if o.script.startswith(MARKER_PREFIX)]
    require(marked == [marker_index], "exactly one marker required")
    marker = outputs[marker_index]
    require(len(marker.script) == len(MARKER_PREFIX) + 32 and marker.satoshis == 0, "invalid marker shape")
    normalized = (*outputs[:marker_index], Output(0, MARKER_PREFIX + ZERO))
    opening = {"domain": "host-only/origin-marker/v1", "effect": projection,
               "count": len(outputs), "outputs": [o.opening() for o in normalized]}
    return sha256(json.dumps(opening, sort_keys=True, separators=(",", ":")).encode()).digest()


def check(projection, outputs, marker_index):
    expected = statement_digest(projection, outputs, marker_index)
    require(outputs[marker_index].script == MARKER_PREFIX + expected, "different executed Origin statement")


def exercise(payments, verified_roles):
    tx = payments["payment"]
    token_vins = [i for i, role in enumerate(verified_roles) if role == 1]
    require(bool(token_vins), "normal transfer must have a token input")

    def cover(projection, outputs, index):
        actual = [vin for vin, _ in projection["parent_links"]]
        require(actual == token_vins, "parent slots do not cover the authenticated token vins")
        check(projection, outputs, index)

    # Candidate links are inert, typed metadata in a proposed protocol. An old
    # B-compact statement has a different ABI and no such parent-link vector.
    effect = {"version": tx.version, "locktime": tx.locktime,
              "in": [(i.outpoint().hex(), i.sequence) for i in tx.inputs]}
    base = {"wire_effect": effect, "profile": "illustrative-approved-family",
            "parent_links": [(vin, f"expected-{vin}") for vin in token_vins]}
    proposed = (*output_model(tx), Output(0, MARKER_PREFIX + ZERO))
    at = len(proposed) - 1
    d = statement_digest(base, proposed, at)
    accepted = (*proposed[:-1], Output(0, MARKER_PREFIX + d))
    cover(base, accepted, at)
    # A weak comparator sees identical authenticated wire/output data. The extra
    # candidate parent statement remains changeable unless the parent anchors it.
    left, right = base["parent_links"]
    wrong = {**base, "parent_links": [(left[0], "alternative-0"), right]}
    require(wrong["wire_effect"] == base["wire_effect"], "counterexample must keep the wire effect fixed")
    rejects = {}
    for name, candidate, rows, index in (
        ("same_producer_and_outputs_changed_parent_statement", wrong, accepted, at),
        ("same_producer_changed_key_family", {**base, "profile": "different-family"}, accepted, at),
        ("omitted_actual_token_input", {**base, "parent_links": [left]}, accepted, at),
        ("empty_transfer_parent_set", {**base, "parent_links": []}, accepted, at),
        ("duplicate_vin_proof_slot", {**base, "parent_links": [left, left]}, accepted, at),
        ("proof_slot_reordered", {**base, "parent_links": [right, left]}, accepted, at),
        ("native_fee_supplied_as_token_parent", {**base, "parent_links": [left, (2, "fee"), right]}, accepted, at),
        ("nonselected_token_output_changed", base,
         (accepted[0], accepted[1], replace(accepted[2], satoshis=accepted[2].satoshis + 1), accepted[3]), at),
        ("ordered_outputs_swapped", base, (accepted[2], accepted[1], accepted[0], accepted[3]), at),
        ("output_omitted", base, (accepted[0], accepted[2], accepted[3]), at - 1),
        ("duplicate_marker", base, (*accepted, accepted[-1]), at + 1),
        ("marker_nonzero_satoshis", base, (*accepted[:-1], replace(accepted[-1], satoshis=1)), at),
        ("marker_payload_changed", base, (*accepted[:-1], proposed[-1]), at),
        ("different_signed_output_effect", base, (*output_model(payments["payment_changed"]), accepted[-1]), at),
    ):
        try:
            cover(candidate, rows, index)
        except ValueError as exc:
            rejects[name] = str(exc)
        else:
            raise AssertionError(f"unexpectedly accepted inert control {name}")
    # Both old effects have a one-byte output count, before and after a marker.
    return {"proposal_only": True, "shared_digest_standin": "SHA-256", "inert_rejections": rejects,
            "basic_shape_accepted": True, "marker_script_bytes": len(accepted[-1].script),
            "marker_txout_bytes": len(accepted[-1].script) + 9}


def exercise_reuse(old, statements, payments):
    first = payments["payment"]
    second = payments["payment_changed"]
    require([i.outpoint() for i in first.inputs] == [i.outpoint() for i in second.inputs],
            "archived alternatives do not spend the same set")
    require(first.txid() != second.txid() and old["txid"] == first.txid(), "wrong archived confirmation")
    siblings = [j for j, role in enumerate(statements["payment"]["output_roles"]) if role == 1]
    require(siblings == [0, 2], "unexpected token output openings")
    return {"historical_competing_transactions_each_passed_script": True,
            "competing_transactions_spend_same_ordered_outpoints": True,
            "archived_confirmed_txid": first.txid(), "signed_control_txid": second.txid(),
            "one_historical_statement_binds_both_token_vouts": siblings}


def exercise_conservation(directory):
    spec = spec_from_file_location("archived_forth_conservation", directory / "measure.py")
    engine = module_from_spec(spec)
    spec.loader.exec_module(engine)
    source = directory / "conserve.fth"
    compiler = engine.SourceCompiler(source.read_text(), source_path=source)
    lock = engine.compile_word(compiler.words["conserve-four"], "stack", spend_entry=True).script
    cases = {}
    for name, ins, outs, expected in (
        ("existing_bls_amounts", [25, 44], [20, 49], True),
        ("another_balanced_output_set", [25, 44], [19, 50], True),
        ("inflation", [25, 44], [20, 50], False),
        ("omitted_input_if_outer_coverage_is_absent", [25], [25], True),
    ):
        actual = bool(engine.evaluate(lock, engine.witness(engine.args_for(ins, outs))))
        require(actual is expected, f"unexpected arithmetic verdict for {name}")
        cases[name] = actual
    return {"scope": "standalone archived Forth Script with inert amount stacks",
            "lock_bytes": len(lock), "lock_sha256": sha256(lock).hexdigest(), "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True, help="local spv-token-slim-confirm archive")
    parser.add_argument("--conservation-dir", required=True, type=Path, help="local c/conserve.fth archive")
    args = parser.parse_args()
    old, parent_statements, payments = inspect(args.archive.resolve())
    data = {"historical_b_compact_replay": old, "actual_statements": parent_statements,
            "proposed_marker_host_model": exercise(payments, parent_statements["payment"]["input_roles"])}
    data["historical_reuse_and_conflict"] = exercise_reuse(old, parent_statements, payments)
    data["forth_conservation"] = exercise_conservation(args.conservation_dir.resolve())
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
