"""Prepare the actual onward payment and both burns from the mined Demo-70 trace."""

import argparse
from hashlib import sha256
from pathlib import Path

from prepare_dual import mined_transaction, selected_inclusion
from prepare_lineage import outpoint, read, save
from proof_lineage import BURN_DOMAIN, parse_outpoint, token_state
from shared.script import asm, push


def prepare(evidence, merge_fixture, output):
    report = read(evidence / "continuing-proof-report.json")
    policy = read(merge_fixture / "policy.json")
    merge = read(merge_fixture / "merge/expect.json")
    profile = bytes.fromhex(report["profile_sha256"])
    code = bytes.fromhex(report["token_code_sha256"])
    if (bytes(policy["profile_sha256"]) != profile or bytes(policy["token_code_sha256"]) != code
            or report["chain_inclusion"] != "isolated-regtest-confirmed" or merge["right_mask"] != 3):
        raise ValueError("expected the same mined dual-issuance policy as the merge receipt")
    output.mkdir()
    save(output / "policy.json", policy)

    def transaction(name, view_name, prev):
        tx, raw = mined_transaction(evidence, report, name)
        if outpoint(tx.inputs[0].txid, tx.inputs[0].vout) != prev:
            raise ValueError(f"{name} does not consume the exact earlier token")
        directory = output / name
        directory.mkdir()
        (directory / "transaction.wire").write_bytes(raw)
        inclusion, checkpoint = selected_inclusion(evidence, report, name, view_name, tx.txid_wire())
        save(directory / "inclusion.json", inclusion)
        save(directory / "checkpoint.json", checkpoint)
        return tx

    def coin(tx, vout, expected):
        item = tx.outputs[vout]
        state = token_state(item, code, managed=False, active_only=True)
        if state["units"] != expected["units"] or state["owner"] != expected["owner"]:
            raise ValueError("unexpected token output in the continuation")
        return {"outpoint": outpoint(tx.txid_wire(), vout), "owner": list(bytes.fromhex(state["owner"])),
                "output_sha256": list(sha256(item.serialize()).digest()), "units": state["units"],
                "satoshis": item.value, "frozen": False}

    payout = outpoint(*parse_outpoint(report["onward_payment"]["input"]["outpoint"]))
    if merge["outputs"][0]["outpoint"] != payout:
        raise ValueError("onward payment differs from the selected merge payout")
    info = report["onward_payment"]
    paid = transaction("onward-payment", "r2-payment", payout)
    onward = [coin(paid, 0, info["recipient"]), coin(paid, 1, info["change"])]

    def burn(name, section, prev):
        info = report["burn"][section]
        tx = transaction(name, name, prev["outpoint"])
        payout, record = tx.outputs
        units = info["burned_units"]
        owner = bytes(prev["owner"])
        if (record.script != asm("OP_0 OP_RETURN") + push(BURN_DOMAIN + profile + bytes([units]))
                or record.value != 0 or prev["units"] != units + info["continuing_units"]):
            raise ValueError(f"{name} does not bind the exact policy and burned amount")
        if info["continuing_units"]:
            survivor = coin(tx, 0, {"owner": owner.hex(), "units": info["continuing_units"]})
            successor = {"Token": survivor}
        else:
            if payout.value != info["refund_satoshis"] or payout.script != push(owner) + asm("OP_CHECKSIG"):
                raise ValueError("terminal burn refund differs from the expected owner and satoshis")
            successor = {"Refund": {"outpoint": outpoint(tx.txid_wire(), 0), "owner": prev["owner"],
                         "output_sha256": list(sha256(payout.serialize()).digest()), "satoshis": payout.value}}
        return {"consumed": prev["outpoint"], "record": outpoint(tx.txid_wire(), 1),
                "output_sha256": list(sha256(record.serialize()).digest()), "units": units, "successor": successor}

    partial = burn("partial-burn", "partial", onward[0])
    terminal = burn("full-burn", "full", partial["successor"]["Token"])
    save(output / "expect.json", {"policy_sha256": merge["policy_sha256"], "merge_payout": payout,
         "onward": onward, "partial": partial, "terminal": terminal})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("evidence", "merge-fixture", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args()
    try:
        prepare(args.evidence, args.merge_fixture, args.output)
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"prepare burn lineage: {error}\n")
