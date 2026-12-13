"""Recompute 1→1 wire costs from a CR05 settlement and the pinned STAS fixture."""

import argparse
from hashlib import sha256
import json
import lzma
from pathlib import Path

from fourthgraph.bsv.script import script_operations
from fourthgraph.bsv.transaction import Outpoint, Transaction, hash256


STAS = Path(__file__).resolve().parents[1] / "raw-graph/evidence/stas.json.xz"
STAS_SHA256 = "13d821dddba92dc1a4bc46fb99a058efde42cd03b55a6a7fa0c3962e6f2adab5"
TOKEN_FIELDS = ("ordered_outpoints", "partner_parent", "sponsor_parent")
SETTLEMENT_FIELDS = ("ordered_outputs", "action", "signature_with_sighash", "forkid_preimage")
FEE_FIELDS = ("signature_with_sighash", "public_key")
VERIFIER_FIELDS = ("signature_with_sighash", "forkid_preimage", "proof_packet")
STAS_FIELDS = ("output_amount", "output_owner_pkh", "output_var2", "change_amount", "change_pkh", "note_data",
               "funding_vout", "funding_txid", "transaction_type", "forkid_preimage", "spend_type", *FEE_FIELDS)


def _transaction(raw, expected_txid=None):
    wire = bytes.fromhex(raw)
    tx = Transaction.parse(wire)
    if tx.serialize() != wire or (expected_txid is not None and tx.txid() != expected_txid):
        raise ValueError("raw transaction differs from its canonical bytes or archived txid")
    return tx


def _archive_transactions(raw):
    return {txid: _transaction(wire, txid) for txid, wire in raw.items()}


def _previous(tx, transactions):
    points = tuple(Outpoint(item.txid, item.vout) for item in tx.inputs)
    if len(points) != len(set(points)):
        raise ValueError("transaction contains duplicate input outpoints")
    parents = tuple(transactions[point.txid[::-1].hex()] for point in points)
    return points, parents, tuple(parent.outputs[point.vout] for point, parent in zip(points, parents, strict=True))


def _fee(tx, previous):
    fee = sum(out.value for out in previous) - sum(out.value for out in tx.outputs)
    if fee < 0:
        raise ValueError("transaction spends more satoshis than its direct parents contain")
    return fee


def _witness(script, names):
    operations = tuple(script_operations(script))
    if len(operations) != len(names):
        raise ValueError("wire witness differs from the archived input ABI")
    rows, payloads = [], []
    for field, op in zip(names, operations, strict=True):
        opcode = op[0]
        if opcode > 78:
            raise ValueError("expected a direct push in the archived input ABI")
        start = 1 if opcode <= 75 else (2, 3, 5)[opcode - 76]
        payload = op[start:]
        rows.append({"field": field, "wire_bytes": len(op), "push_payload_bytes": len(payload)})
        payloads.append(payload)
    return rows, payloads


def _settlement(tx, transactions, edition, sats):
    points, parents, previous = _previous(tx, transactions)
    stas = edition == "STAS"
    if len(points) != (2 if stas else 3) or len(tx.outputs) != 2:
        raise ValueError("expected one colored input, one colored output and one ordinary fee input with change")
    sponsor = previous[1].script
    if ([previous[0].value, tx.outputs[0].value] != [sats, sats]
            or (len(sponsor), sponsor[:3], sponsor[-2:]) != (25, b"\x76\xa9\x14", b"\x88\xac")
            or tx.outputs[1].script != sponsor or (not stas and previous[2].value != 0)):
        raise ValueError("expected equal colored value, ordinary P2PKH change and zero-value verifier input")

    names = STAS_FIELDS if stas else TOKEN_FIELDS + (("verifier_parent",) if edition == "CR05" else ()) + SETTLEMENT_FIELDS
    holder, payloads = _witness(tx.inputs[0].script, names)
    fee, _ = _witness(tx.inputs[1].script, FEE_FIELDS)
    witnesses = [holder, fee]
    ordered = b"".join(out.serialize() for out in tx.outputs)
    preimage = payloads[-4] if stas else payloads[-1]
    if preimage[-40:-8] != hash256(ordered):
        raise ValueError("holder preimage does not commit to the actual ordered outputs")
    body_bytes = None
    if not stas:
        verifier, _ = _witness(tx.inputs[2].script, VERIFIER_FIELDS)
        witnesses.append(verifier)
        opened = [b"".join(vin.outpoint() for vin in tx.inputs), b"", parents[1].serialize()]
        if edition == "CR05":
            opened.append(parents[2].serialize())
        if payloads[:-2] != opened + [ordered, b"\0"]:
            raise ValueError("holder witness does not authenticate the resolved parents and ordered outputs")
        state = b"\x4c\xaaCR" + bytes((int(edition[-1]),))
        code = previous[0].script[173:]
        if (any(not out.script.startswith(state) or out.script[171:173] != b"\0\xab"
               or out.script[173:] != code for out in (previous[0], tx.outputs[0]))
                or preimage[107:-52] != code):
            raise ValueError("expected the same active covenant body in input, output and ForkID preimage")
        body_bytes = len(code)

    wire_bytes = len(tx.serialize())
    input_scripts = [len(vin.script) for vin in tx.inputs]
    output_scripts = [len(out.script) for out in tx.outputs]
    unique = {parent.txid(): len(parent.serialize()) for parent in parents}
    row = {
        "txid": tx.txid(), "transaction_bytes": wire_bytes, "colored_sats": sats,
        "fee_sats": _fee(tx, previous), "input_sats": [out.value for out in previous],
        "output_sats": [out.value for out in tx.outputs], "input_outpoints": [point.text() for point in points],
        "input_scripts": input_scripts, "output_scripts": output_scripts,
        "previous_lock_scripts": [len(out.script) for out in previous],
        "framing_bytes": wire_bytes - sum(input_scripts) - sum(output_scripts),
        "input_witness_fields": witnesses,
        "direct_closure": {"transaction_and_parent_bytes": wire_bytes + sum(unique.values()),
                           "parent_bytes": sum(unique.values()), "parents": unique},
    }
    if body_bytes is not None:
        row["covenant_body_bytes"] = body_bytes
        row["covenant_body_copies"] = 3
        row["bytes_excluding_covenant_bodies"] = wire_bytes - 3 * body_bytes
    return row


def audit_cr05(path):
    raw = path.read_bytes()
    evidence = json.loads(raw)
    tx = _transaction(evidence["transaction_hex"], evidence["txid"])
    parents = tuple(_transaction(wire) for wire in evidence["previous_transactions"])
    if tuple(parent.txid_wire() for parent in parents) != tuple(vin.txid for vin in tx.inputs):
        raise ValueError("CR05 previous transactions differ from the actual vin order")
    row = _settlement(tx, {parent.txid(): parent for parent in parents}, "CR05", 10_000)
    opening = row["input_witness_fields"][0][3]
    preparation = parents[2]
    if (evidence["wire_bytes"] != row["transaction_bytes"]
            or evidence["direct_verifier_parent_bytes"] != len(preparation.serialize())
            or evidence["direct_verifier_parent_push_bytes"] != opening["wire_bytes"]
            or evidence["verifier"] != row["input_outpoints"][2]
            or evidence["proof_packet_bytes"] != row["input_witness_fields"][2][2]["wire_bytes"]):
        raise ValueError("CR05 receipt differs from its decoded transaction, verifier preparation or proof witness")
    row["bytes_excluding_verifier_parent_opening"] = row["transaction_bytes"] - opening["wire_bytes"]
    row["bytes_excluding_verifier_opening_and_covenant_bodies"] = (
        row["bytes_excluding_covenant_bodies"] - opening["wire_bytes"]
    )
    return {"archive_sha256": sha256(raw).hexdigest(), "settlement": row,
            "dedicated_preparation": {"count": 1, "txid": preparation.txid(),
                                      "transaction_bytes": len(preparation.serialize()), "fee_sats": None},
            "preparation_fee_scope": "preparation funding parents are absent from this archive"}


def audit_stas():
    raw = STAS.read_bytes()
    if sha256(raw).hexdigest() != STAS_SHA256:
        raise ValueError("expected the pinned STAS archive")
    evidence = json.loads(lzma.decompress(raw))
    transactions = _archive_transactions(evidence["transactions"])
    cases = {}
    for label, sats in (("full", 10_000), ("left-parent", 4_000), ("right-parent", 6_000)):
        saved = evidence["cases"][label]
        row = _settlement(transactions[saved["txid"]], transactions, "STAS", sats)
        if (row["transaction_bytes"], row["fee_sats"], row["input_scripts"], row["output_scripts"]) != (
            saved["bytes"], saved["fee_sats"], saved["unlock_bytes"], saved["output_lock_bytes"]
        ):
            raise ValueError(f"STAS {label} differs from the archived wire measurements")
        cases[label] = row
    preparations = {}
    for label in ("preparation", "issuance"):
        current = transactions[evidence["cases"][label]["txid"]]
        _, _, previous = _previous(current, transactions)
        preparations[label] = {"txid": current.txid(), "transaction_bytes": len(current.serialize()),
                               "fee_sats": _fee(current, previous)}
    return {"archive_sha256": STAS_SHA256, "settlements": cases, **preparations}


def audit_cr04(directory):
    """Measure 4,000/6,000 sat branch payments from either Foundry archive format."""
    report_name = "lifecycle.json" if (directory / "lifecycle.json").is_file() else "report.json"
    raw = (directory / report_name).read_bytes()
    report = json.loads(raw)
    replay = report.get("script_replay", report)
    with lzma.open(directory / "transactions.json.xz", "rt", encoding="utf-8") as archive:
        transactions = _archive_transactions(json.load(archive))
    cases = {}
    for label, sats in (("left", 4_000), ("right", 6_000)):
        saved = replay["cases"][label]
        row = _settlement(transactions[saved["txid"]], transactions, "CR04", sats)
        if (row["transaction_bytes"], row["fee_sats"]) != (saved["tx_bytes"], saved["fee_sats"]):
            raise ValueError(f"CR04 {label} differs from the archived wire measurements")
        cases[label] = row
    batch = transactions[replay["verifier_slots"]["funding_txid"]]
    slots = sum(out.value == 0 and out.script == batch.outputs[0].script for out in batch.outputs)
    if slots != replay["verifier_slots"]["funded"] or slots != 6:
        raise ValueError("expected the six recorded CR04 verifier outputs")
    funding = directory / "funding.json"
    if funding.is_file():
        for related in json.loads(funding.read_bytes()).values():
            parent = _transaction(related["raw"], related["txid"])
            transactions[parent.txid()] = parent
    batch_fee = None
    if all(vin.txid[::-1].hex() in transactions for vin in batch.inputs):
        _, _, previous = _previous(batch, transactions)
        batch_fee = _fee(batch, previous)
    issuance = transactions[replay["cases"]["issue"]["txid"]]
    _, _, previous = _previous(issuance, transactions)
    return {"archive_sha256": sha256(raw).hexdigest(), "settlements": cases,
            "issuance": {"txid": issuance.txid(), "transaction_bytes": len(issuance.serialize()),
                         "fee_sats": _fee(issuance, previous)},
            "dedicated_preparation": {"count": 1, "txid": batch.txid(), "transaction_bytes": len(batch.serialize()),
                                      "verifier_slots": slots, "fee_sats": batch_fee}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("settlement", type=Path, help="archived CR05 settlement JSON with exact previous transactions")
    parser.add_argument("--cr04", type=Path, help="optional CR04 Foundry archive directory")
    args = parser.parse_args()
    try:
        report = {"cr05": audit_cr05(args.settlement), "stas": audit_stas()}
        if args.cr04 is not None:
            report["cr04"] = audit_cr04(args.cr04)
    except (IndexError, KeyError, OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
