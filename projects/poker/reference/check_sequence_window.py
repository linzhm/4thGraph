"""Compare CSV's Script behaviour with the timing Poker would need."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from tx_engine import Tx

from fourthgraph import PROJECT_VERSION
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import number
from fourthgraph.bsv.transaction import Input, Output, Transaction

from check_active_duty_window import DUTY_CONFIRMATIONS, MINIMUM_RESPONSE_BLOCKS, require, response_blocks


RELATIVE_SEQUENCE = DUTY_CONFIRMATIONS + MINIMUM_RESPONSE_BLOCKS
ORIGINAL_HEIGHT = 1100
REPLACEMENT_HEIGHT = 1106
PRE_CHRONICLE = 1_000_000
POST_CHRONICLE = 2


def script_checks():
    # OP_CHECKSEQUENCEVERIFY (NOP3), OP_DROP, OP_1. A disposable test lock.
    lock = number(RELATIVE_SEQUENCE) + bytes.fromhex("b27551")
    duty = Transaction((Input(sha256(b"#418 sequence control seed").digest(), 0),),
                       (Output(90_000, lock),))
    prevout = Input(duty.txid_wire(), 0)
    short = Transaction((Input(prevout.txid, prevout.vout, sequence=RELATIVE_SEQUENCE - 1),),
                        (Output(89_000, b"\x51"),))
    threshold = Transaction((Input(prevout.txid, prevout.vout, sequence=RELATIVE_SEQUENCE),),
                            (Output(89_000, b"\x51"),))
    fixtures = (
        ("legacy_short_sequence", short, ORIGINAL_HEIGHT, 1107, PRE_CHRONICLE, True, "rejected"),
        ("legacy_threshold_same_block", threshold, ORIGINAL_HEIGHT, 1100, PRE_CHRONICLE, True, "accepted"),
        ("post_genesis_short_sequence", short, ORIGINAL_HEIGHT, 1107, PRE_CHRONICLE, False, "accepted"),
        ("post_chronicle_short_sequence", short, ORIGINAL_HEIGHT, 1107, POST_CHRONICLE, False, "accepted"),
        ("threshold_same_block", threshold, ORIGINAL_HEIGHT, 1100, PRE_CHRONICLE, False, "accepted"),
        ("threshold_original_height", threshold, ORIGINAL_HEIGHT, 1107, PRE_CHRONICLE, False, "accepted"),
        ("threshold_reincluded_parent", threshold, REPLACEMENT_HEIGHT, 1107, PRE_CHRONICLE, False, "accepted"),
    )
    parent = Tx.parse(duty.serialize())
    cases = {}
    for label, spend, parent_height, height, activation, legacy, expected in fixtures:
        candidate = Tx.parse(spend.serialize())
        require(candidate.serialize() == spend.serialize(), f"chain-gang changed fixture bytes: {label}")
        try:
            candidate.validate_with_chronicle_context(
                [parent], height, activation, [(duty.txid(), 0, parent_height)],
                consensus_only=True, pregenesis_outpoints=[(duty.txid(), 0)] if legacy else None,
            )
        except ValueError as error:
            diagnostic = str(error)
            require(diagnostic == "Error evaluating the script `sequence greater than tx`",
                    f"{label}: unexpected engine error: {diagnostic}")
            verdict = "rejected"
        else:
            diagnostic = None
            verdict = "accepted"
        require(verdict == expected, (label, verdict, diagnostic))
        cases[label] = {
            "status": verdict, "diagnostic": diagnostic, "spend_txid": spend.txid(),
            "parent_height": parent_height, "spend_height": height, "activation_height": activation,
            "pre_genesis_utxo": legacy, "sequence": spend.inputs[0].sequence,
        }
    return {"duty_outpoint": f"{duty.txid()}:0", "lock_hex": lock.hex(),
            "raw_by_txid": {tx.txid(): tx.serialize().hex() for tx in (duty, short, threshold)}, "checks": cases}


def relative_delay_model():
    rows = (
        ("material_with_duty", ORIGINAL_HEIGHT, ORIGINAL_HEIGHT, 1107, 5),
        ("material_after_confirmation", ORIGINAL_HEIGHT, 1102, 1107, 4),
        ("old_deadline_after_reorg", REPLACEMENT_HEIGHT, REPLACEMENT_HEIGHT, 1107, 0),
        ("hypothetical_relative_reset", REPLACEMENT_HEIGHT, REPLACEMENT_HEIGHT, 1113, 5),
    )
    results = {}
    for label, duty_height, ready_height, first_default, expected in rows:
        start = max(duty_height + DUTY_CONFIRMATIONS - 1, ready_height)
        slots = response_blocks(start, first_default)
        require(slots == expected, (label, slots))
        results[label] = {
            "duty_height": duty_height, "material_ready_height": ready_height, "start": start,
            "illustrative_first_default_height": first_default, "response_blocks": slots,
        }
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    engine = chain_metadata()
    require(engine["commit"] == CONTEXT_PIN, f"use the repository's pinned chain-gang build: {engine}")
    report = {
        "issue": 418, "compiler_version": PROJECT_VERSION, "chain_gang": engine,
        "scope": "offline input Scripts at supplied heights",
        "sequence_operand": RELATIVE_SEQUENCE, "chain_gang_replay": script_checks(),
        "hypothetical_relative_delay_model": relative_delay_model(),
    }
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print("Seven Script checks and four timing controls matched.")


if __name__ == "__main__":
    main()
