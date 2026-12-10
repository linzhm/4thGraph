"""Replay Poker duty-window inputs with chain-gang and a separate chain-event model."""

import argparse
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path

from fourthgraph import PROJECT_VERSION
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, validate_spend
from fourthgraph.bsv.transaction import Transaction, hash256


REFERENCE = Path(__file__).resolve().parent
HISTORY = REFERENCE.parent / "versions" / "obligation-timing-regtest"
CANDIDATE_SHA256 = "a2157dc9ee9ec2b5c33c965776bf5d843a7f6093f10e53baa0df6512886dd4b6"
COINBASE_MATURITY = 100
DUTY_CONFIRMATIONS = 2
MINIMUM_RESPONSE_BLOCKS = 5


def require(condition, context):
    if not condition:
        raise ValueError(context)


def read_fixture(path, digest):
    content = path.read_bytes()
    require(sha256(content).hexdigest() == digest, f"fixture hash mismatch: {path.name}")
    return json.loads(content)


def replay(request, expected, diagnostic=None):
    result = validate_spend(request)
    require((result["status"], result.get("diagnostic")) == (expected, diagnostic), result)
    return result


def historical_request(spend, parent, parent_height):
    return {
        "schema": REQUEST_SCHEMA,
        "transaction_hex": spend["raw"],
        "parents": [parent["raw"]],
        "utxo_heights": [parent_height],
        "spend_height": spend["height"],
        "activation_height": 1_000_000,
    }


def historical_replays():
    hashes = {name: digest for digest, name in
              (line.split() for line in (HISTORY / "SHA256SUMS").read_text().splitlines())}
    late = read_fixture(HISTORY / "late-parent.json", hashes["late-parent.json"])["cases"]
    seq = read_fixture(HISTORY / "relative-window.json", hashes["relative-window.json"])["cases"]
    fold, default = late["fold"], late["default"]
    parent, child = seq["same_block_parent"], seq["same_block_sequence_five_child"]
    require(fold["height"] == default["height"], "expected historical same-block Fold and Default")
    require(parent["height"] == child["height"] and child["sequence"] == 5,
            "expected historical same-block sequence control")
    return {
        "fixture_sha256": {name: hashes[name] for name in ("late-parent.json", "relative-window.json")},
        "late_fold": replay(historical_request(fold, late["fund"], late["fund"]["height"]), "accepted"),
        "same_block_default": replay(historical_request(default, fold, fold["height"]), "accepted"),
        "same_block_sequence_five": replay(historical_request(child, parent, parent["height"]), "accepted"),
        "late_fold_response_blocks": response_blocks(fold["height"], default["height"]),
        "sequence_five_response_blocks": response_blocks(parent["height"], child["height"]),
    }


def coinbase_replays(fixture):
    cases = fixture["cases"]
    first = cases["initial_mature_default"]["request"]
    second = cases["replacement_mature_default"]["request"]
    return {
        "signed_response": replay(cases["signed_response"]["request"], "accepted"),
        "signed_response_before_maturity": replay(dict(cases["signed_response"]["request"], spend_height=209), "accepted"),
        "wrong_response_key": replay(cases["wrong_response_key"]["request"], "rejected",
                                     "Error evaluating the script `Top of stack is false`"),
        "default_same_block_as_obligation": replay(dict(first, spend_height=110), "accepted"),
        "default_last_immature_block": replay(dict(first, spend_height=209), "accepted"),
        "default_at_first_maturity": replay(first, "accepted"),
        "replacement_at_original_maturity": replay(dict(second, spend_height=210), "accepted"),
        "replacement_at_own_maturity": replay(second, "accepted"),
        "unavailable_ticket_parent": replay(dict(first, parents=first["parents"][:1]), "request_error",
                                            "input 1 has no matching parent output"),
        "changed_payout": replay(cases["changed_payout"]["request"], "rejected",
                                 "Error evaluating the script `OP_EQUALVERIFY operands are not equal`"),
    }


@dataclass(frozen=True)
class Inclusion:
    height: int
    block: str


def inspect_fixture_block(fixture, block_name, request_name):
    """Check the supplied two-leaf commitment without inferring active-chain membership."""
    block = fixture["blocks"][block_name]
    request = fixture["cases"][request_name]["request"]
    duty, ticket = (bytes.fromhex(item) for item in request["parents"])
    raw = bytes.fromhex(block["raw"])
    header = raw[:80]
    require(raw[80:] == b"\x02" + ticket + duty, "fixture does not contain the ticket and duty")
    require(header[36:68] == hash256(hash256(ticket) + hash256(duty)), "fixture Merkle root mismatch")
    require(hash256(header)[::-1].hex() == block["hash"], "fixture header hash mismatch")
    transaction = Transaction.parse(duty)
    funding = Transaction.parse(ticket)
    default = Transaction.parse(bytes.fromhex(request["transaction_hex"]))
    require(funding.inputs[0].txid == bytes(32) and funding.inputs[0].vout == 0xFFFFFFFF,
            "fixture maturity input is not a coinbase")
    require([(item.txid, item.vout) for item in default.inputs] == [(transaction.txid_wire(), 0), (funding.txid_wire(), 1)],
            "fixture Default must spend the exact duty and ticket outputs")
    return Inclusion(block["height"], block["hash"]), {
        "duty_outpoint": f"{transaction.txid()}:0",
        "ticket_outpoint": f"{funding.txid()}:1",
        "duty_sats": transaction.outputs[0].value,
        "ticket_sats": funding.outputs[1].value,
        "locking_script_sha256": sha256(transaction.outputs[0].script).hexdigest(),
    }


def response_blocks(start, first_default):
    return max(0, first_default - start - 1)


def assess(view_height, proof_block, live_duty, live_ticket, materials_height, available=True):
    """Apply acceptance rules to fixture-provided active-chain observations."""
    if not available:
        return {"verdict": "indeterminate_chain_or_relay"}
    if live_duty is None or live_ticket is None:
        return {"verdict": "missing_active_outpoint"}
    if live_duty != proof_block or live_ticket != live_duty:
        return {"verdict": "wrong_active_anchor"}
    if materials_height is None or materials_height > view_height:
        return {"verdict": "materials_unavailable"}

    start = max(live_duty.height + DUTY_CONFIRMATIONS - 1, materials_height)
    maturity = live_ticket.height + COINBASE_MATURITY
    minimum_default = start + MINIMUM_RESPONSE_BLOCKS + 1
    blocks = response_blocks(start, maturity)
    if maturity < minimum_default:
        verdict = "insufficient_window"
    elif view_height < maturity:
        verdict = "before_maturity"
    else:
        verdict = "eligible_in_model"
    return {
        "verdict": verdict, "start": start, "ticket_maturity": maturity,
        "minimum_default_height": minimum_default, "response_blocks_at_ticket_maturity": blocks,
    }


def chain_event_replays(initial, replacement):
    scenarios = (
        ("initial_before_maturity", (209, initial, initial, initial, 110), "before_maturity"),
        ("initial_at_maturity", (210, initial, initial, initial, 110), "eligible_in_model"),
        ("old_proof_after_reorg", (210, initial, replacement, replacement, 111), "wrong_active_anchor"),
        ("active_mature_ticket_with_no_active_duty", (210, initial, None, initial, 110), "missing_active_outpoint"),
        ("mature_ticket_for_a_different_block", (210, replacement, replacement, initial, 111), "wrong_active_anchor"),
        ("replacement_at_original_maturity", (210, replacement, replacement, replacement, 111), "before_maturity"),
        ("replacement_at_own_maturity", (211, replacement, replacement, replacement, 111), "eligible_in_model"),
        ("materials_leave_five_blocks", (210, initial, initial, initial, 204), "eligible_in_model"),
        ("materials_leave_four_blocks", (210, initial, initial, initial, 205), "insufficient_window"),
        ("materials_not_available", (210, initial, initial, initial, None), "materials_unavailable"),
        ("chain_or_relay_assumption_fails", (210, initial, initial, initial, 110, False), "indeterminate_chain_or_relay"),
    )
    results = {}
    for label, inputs, expected in scenarios:
        verdict = assess(*inputs)
        require(verdict["verdict"] == expected, (label, verdict))
        height, proof, duty, ticket, materials, *availability = inputs
        results[label] = {
            "height": height, "proof_block": asdict(proof),
            "active_duty": asdict(duty) if duty else None,
            "active_ticket": asdict(ticket) if ticket else None,
            "materials_available_height": materials,
            "chain_and_relay_assumptions_hold": availability[0] if availability else True,
            **verdict,
        }
    require(results["materials_leave_five_blocks"]["response_blocks_at_ticket_maturity"] == 5,
            "expected exactly five usable blocks")
    require(results["materials_leave_four_blocks"]["response_blocks_at_ticket_maturity"] == 4,
            "expected exactly four usable blocks")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    fixture = read_fixture(REFERENCE / "active-duty-window" / "coinbase-candidate.json", CANDIDATE_SHA256)
    initial, first = inspect_fixture_block(fixture, "initial", "initial_mature_default")
    replacement, second = inspect_fixture_block(fixture, "replacement", "replacement_mature_default")
    require(first["duty_outpoint"] == second["duty_outpoint"], "expected the same duty after re-inclusion")
    require(first["ticket_outpoint"] != second["ticket_outpoint"], "expected a new ticket after re-inclusion")
    scripts = coinbase_replays(fixture)
    require(scripts["default_same_block_as_obligation"]["txid"] == scripts["default_at_first_maturity"]["txid"],
            "expected unchanged Default bytes across height contexts")
    report = {
        "issue": 418,
        "fourthgraph_version": PROJECT_VERSION,
        "candidate_fixture_sha256": CANDIDATE_SHA256,
        "window_parameters": {
            "duty_confirmations": DUTY_CONFIRMATIONS, "minimum_response_blocks": MINIMUM_RESPONSE_BLOCKS,
            "coinbase_maturity": COINBASE_MATURITY,
        },
        "candidate_outpoints": {"initial": first, "replacement": second},
        "historical_replay": historical_replays(),
        "chain_gang_replay": scripts,
        "chain_event_model": chain_event_replays(initial, replacement),
        "candidate_status": "BLOCKED",
        "reason": "The candidate Script does not authenticate an active-chain duty start or enforce material readiness.",
    }
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print("Historical same-block regressions: 2; chain-gang candidate checks: 10; chain-event scenarios: 11.")
    print("BLOCKED: active-chain duty start and material-ready minimum window are not enforced by the candidate.")


if __name__ == "__main__":
    main()
