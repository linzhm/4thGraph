"""Open the actual Demo-70 mint and its successors from an isolated replay."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from managed_issuance import approved_output
from managed_lifecycle import companion_funding, funding_lock
from proof_lineage import parse_outpoint, token_state
from shared.transaction import Transaction, hash256, preimage_all
from testnet_rpc import verify_probe


def read(path):
    return json.loads(path.read_bytes())


def save(path, record):
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def outpoint(txid, vout):
    return {"txid_wire": list(txid), "vout": vout}


def selected(packet, block):
    raw = bytes.fromhex(packet["raw"])
    opening = verify_probe(packet, bytes.fromhex(packet["header"]), block["height"])
    if opening["txid"] != block["txid"] or opening["block_hash"] != block["block_hash"]:
        raise ValueError("receipt differs from the selected node block or exact outpoint")
    return Transaction.parse(raw), raw


def prepare(evidence, node, output, management=False):
    deployment = read(evidence / "deployment.operator.json")
    approval = deployment["policy"]
    report = read(node / "summary.json")
    fixture = read(evidence / "continuing-proof-report.json")
    if approval["network"] != "regtest" or approval["profile"]["approval"] != "test-only" or report["scope"] != "isolated-regtest-node-admission":
        raise ValueError("expected the approved single-right regtest deployment and node replay")
    right_packet = read(node / "genesis-right/inclusion.receipt.json")
    right, right_wire = selected(right_packet, report["issuance_receipts"]["genesis-right"])
    mint_packet = read(node / "authorized-mint/inclusion.receipt.json")
    mint_block = report["issuance_receipts"]["authorized-mint"]
    mint, mint_wire = selected(mint_packet, mint_block)
    rights = approval["issuance"]["rights"]
    mints = approval["issuance"]["mint_outputs"]
    if len(right.outputs) != 1 or len(mint.outputs) != 1 or len(rights) != 1 or len(mints) != 1:
        raise ValueError("expected one approved right and one mint output")
    right_hash = sha256(approved_output(right.outputs[0], rights[0]).serialize()).digest()
    mint_hash = sha256(approved_output(mint.outputs[0], mints[0]).serialize()).digest()
    anchor, anchor_vout = parse_outpoint(approval["anchor"])
    profile_hash = bytes.fromhex(approval["profile_sha256"])
    code_hash = bytes.fromhex(approval["token_code_sha256"])
    lock_hash = bytes.fromhex(approval["verifier_lock_sha256"])
    first_request = read(evidence / fixture["cases"]["first-payment"]["spend_request"])
    signed, sats = companion_funding(approval)
    _, script_code = funding_lock(Transaction.parse(bytes.fromhex(first_request["parents"][1])), lock_hash,
                                  signed=signed, satoshis=sats)
    policy_hash = sha256(b"4thGraph/demo70/lineage-policy/v1\0" + profile_hash + anchor + anchor_vout.to_bytes(4, "little")
                         + right_hash + mint_hash + code_hash + lock_hash + sats.to_bytes(8, "little")
                         + sha256(script_code).digest()).digest()
    policy = {"profile_sha256": list(profile_hash), "anchor": outpoint(anchor, anchor_vout),
              "right_output_sha256": list(right_hash), "mint_output_sha256": list(mint_hash),
              "token_code_sha256": list(code_hash), "verifier_lock_sha256": list(lock_hash),
              "verifier_satoshis": sats, "verifier_script_code": list(script_code)}
    output.mkdir()
    save(output / "policy.json", policy)
    (output / "right.wire").write_bytes(right_wire)

    def case(name, tx, raw, packet, block, vout, transfer_count, *, frozen=False, sighash=None):
        selected_output = tx.outputs[vout]
        state = token_state(selected_output, code_hash, managed=True)
        if state["frozen"] != frozen:
            raise ValueError(f"{name} has an unexpected freeze state")
        coin = {"outpoint": outpoint(tx.txid_wire(), vout), "output_sha256": list(sha256(selected_output.serialize()).digest()),
                "owner": list(bytes.fromhex(state["owner"])), "units": state["units"], "frozen": frozen,
                "satoshis": selected_output.value}
        expected = {"policy_sha256": list(policy_hash), "coin": coin, "transfer_count": transfer_count,
                    "token_input": outpoint(tx.inputs[0].txid, tx.inputs[0].vout) if sighash is not None else None,
                    "verifier_forkid_all": list(sighash) if sighash is not None else None}
        directory = output / name
        directory.mkdir()
        (directory / "payment.wire").write_bytes(raw)
        save(directory / "expect.json", expected)
        save(directory / "recipient.json", {"policy_sha256": list(policy_hash), "outpoint": coin["outpoint"],
                                            "owner": coin["owner"], "units": coin["units"], "frozen": frozen})
        save(directory / "inclusion.json", {key: packet[key] for key in ("header", "height", "index", "leaf_count", "siblings")})
        save(directory / "checkpoint.json", {"network": "regtest", "height": block["height"], "block_hash": block["block_hash"]})

    case("mint", mint, mint_wire, mint_packet, mint_block, 0, 0)
    cases = [("first", read(node / "first-payment/inclusion.receipt.json"), report["first_payment_receipt"],
              first_request, 0 if management else 1, 1, False)]
    if management:
        for name, stage, frozen in (("freeze", "freeze-carol", True), ("unfreeze", "unfreeze-carol", False)):
            packet = read(node / stage / "inclusion.receipt.json")
            block = report["management_receipts"][stage]
            request = read(evidence / fixture["cases"][stage]["spend_request"])
            cases.append((name, packet, block, request, 0, 1, frozen))
    else:
        renewal = node / "renewal/renewal-hop-1"
        latest_packet = read(renewal / "receipt.json")
        latest_height = report["wallet_local_renewal"]["hops"][0]
        latest_block = {"height": latest_height["height"], "txid": latest_height["txid"],
                        "block_hash": hash256(bytes.fromhex(latest_packet["header"]))[::-1].hex()}
        cases.append(("second", latest_packet, latest_block, read(renewal / "spend-request.json"), 0, 2, False))
    previous = (mint.txid_wire(), 0)
    for name, packet, block, request, vout, count, frozen in cases:
        tx, raw = selected(packet, block)
        if (tx.inputs[0].txid, tx.inputs[0].vout) != previous or raw.hex() != request["transaction_hex"]:
            raise ValueError(f"{name} does not spend the preceding approved output in the selected replay")
        _, code = funding_lock(Transaction.parse(bytes.fromhex(request["parents"][1])), lock_hash, signed=signed, satoshis=sats)
        if code != script_code:
            raise ValueError("payment uses a different companion scriptCode")
        case(name, tx, raw, packet, block, vout, count, frozen=frozen,
             sighash=hash256(preimage_all(tx, 1, sats, script_code)))
        previous = (tx.txid_wire(), vout)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("evidence", "node", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--management", action="store_true", help="follow the first holder's freeze and unfreeze")
    args = parser.parse_args()
    try:
        prepare(args.evidence, args.node, args.output, args.management)
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"prepare lineage: {error}\n")
