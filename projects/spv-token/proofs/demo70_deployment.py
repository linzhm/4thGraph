"""Export the managed fixture's native issuance and P2PKH funding as CLI inputs."""

import argparse
from hashlib import sha256
from pathlib import Path

from build_demo70_same_spend import read, require, write


def export_deployment(out, report, capital_hex):
    from fourthgraph.bsv.script import script_operations
    from fourthgraph.bsv.transaction import Transaction
    from lifecycle_profile import fixture_key

    def tx(raw):
        return Transaction.parse(bytes.fromhex(raw))

    def pin(output):
        return {"satoshis": output.value, "script_sha256": sha256(output.script).hexdigest()}

    def approval(transaction):
        first = next(script_operations(transaction.inputs[0].script))
        require(first[0] == len(first) - 1 and first[-1] == 0x41, "expected direct ForkID ALL signature push")
        return first[1:-1].hex()

    profile = report["profile"]
    require(profile["companion_funding"] == "signed-p2pkh-v1", "expected the signed funding fixture")
    capital = tx(capital_hex)
    mined = {row["txid"]: row["height"] for row in report["node"]["transactions"].values()}
    rights = read(out / report["cases"]["genesis-right"]["spend_request"])
    mint = read(out / report["cases"]["authorized-mint"]["spend_request"])
    anchor = tx(rights["parents"][0])
    issued = tx(rights["transaction_hex"])
    minted = tx(mint["transaction_hex"])
    for transaction, build_name in ((anchor, "issuance-anchor"), (issued, "mint-right")):
        build = read(out / f"{build_name}-build.json")["artifact"]
        require(pin(transaction.outputs[0])["script_sha256"] == build["script_sha256"],
                f"{build_name}: mined output differs from the compiler artifact")
    issuer = fixture_key(profile["issuer"]).verifying_key.to_string("compressed").hex()
    policy = {"schema": "spv-token.demo70-lineage-policy/1", "network": "regtest", "anchor": report["approved_anchor"],
              "state_encoding": profile["state_encoding"], "manager_key": profile["manager_key"],
              "profile_sha256": report["profile_sha256"], "token_code_sha256": report["token_code_sha256"],
              "verifier_lock_sha256": report["verifier_sha256"], "chronicle_activation_height": 2, "profile": profile,
              "issuance": {"issuer_key": issuer, "anchor": pin(anchor.outputs[0]), "rights": [pin(issued.outputs[0])],
                           "mint_outputs": [pin(minted.outputs[0])]}}

    def operation(action, transaction, parent, role, intent):
        txin, = transaction.inputs
        require(txin.txid == parent.txid_wire(), f"{action}: input differs from the supplied mined parent")
        return {"action": action, "txid": transaction.txid(), "signed_transaction": transaction.serialize().hex(),
                "intent": {**intent, "input": {"transaction": parent.serialize().hex(), "vout": txin.vout}},
                "signatures": {role: approval(transaction)},
                "context": {"spend_height": mined[transaction.txid()], "input_heights": [mined[parent.txid()]]}}

    def funding(transaction, destination):
        _, owner = script_operations(transaction.inputs[0].script)
        require(len(owner) == 34 and owner[0] == 33, "expected a compressed P2PKH funding key")
        output, = transaction.outputs
        fee = capital.outputs[transaction.inputs[0].vout].value - output.value
        return operation("fund", transaction, capital, "funder", {
            "owner": owner[1:].hex(), "destination": destination, "output_script": output.script.hex(), "fee_satoshis": fee})

    operations = {"anchor-funding": funding(anchor, "anchor"),
                  "issuance-rights": operation("issue", issued, anchor, "issuer", {
                      "stage": "rights", "output_scripts": [issued.outputs[0].script.hex()]}),
                  "issuer-mint": operation("issue", minted, issued, "issuer", {
                      "stage": "mint", "output_scripts": [minted.outputs[0].script.hex()]})}
    for name in ("first-payment", "freeze-carol", "unfreeze-carol", "restored-holder-transfer", "partial-burn", "full-burn"):
        if name in report["operator_operations"]:
            request = read(out / report["cases"][name]["spend_request"])
            operations[f"{name}-funding"] = funding(tx(request["parents"][1]), "verifier")
    return {"policy": policy, "operations": operations}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--capital", type=Path, required=True, help="JSON containing the exact mined capital transaction in raw")
    args = parser.parse_args()
    try:
        out = args.evidence
        write(out / "deployment.operator.json", export_deployment(out, read(out / "continuing-proof-report.json"),
                                                                  read(args.capital)["raw"]))
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"deployment export failed: {error}\n")


if __name__ == "__main__":
    main()
