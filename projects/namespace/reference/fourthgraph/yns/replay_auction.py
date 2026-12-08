"""Rebuild both policy witnesses for confirmed BID and SETTLE transactions."""

import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "fourthgraph")]
from yns_fourthgraph import _backend, build


def read_approved(path, digest):
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"{Path(path).name} differs from the approved digest")
    return json.loads(raw)


def fixture_wallet(checkout):
    """Return a signer using only the public deterministic regtest key material."""
    from paired_auction.replay import _key, funding_witness

    payments, script = _backend(checkout, ("native_payments", "script"))
    keys = {payments.p2pk_lock(public).hex(): key for key, public, _ in (_key(20), _key(21))}

    def sign(request):
        signer = keys.get(request["previous_output_script_hex"])
        if signer is None or request["sighash"] != 0x41:
            raise ValueError("fixture wallet does not control this funding output or signing mode")
        return funding_witness(signer, bytes.fromhex(request["digest_hex"]), request["sighash"], script.push)

    return sign


def replay(checkout, manifest, digest, receipt_path, receipt_digest, *, funding_signer=None):
    (tx,) = _backend(checkout, ("transaction",))
    from fourthgraph.bsv.spend_validation import validate_spend
    from fourthgraph.workflow.project_contract import ContractError, ProjectContract, checked_file

    manifest = Path(manifest).resolve()
    project = read_approved(manifest, digest)
    receipt = read_approved(receipt_path, receipt_digest)
    profiles = {"yns.lease-lifecycle-regtest/1": "auction_lease", "yns.paired-root-regtest/1": "auction_pair"}
    profile = profiles.get(receipt.get("schema"))
    if profile is None:
        raise ValueError("expected a recognized auction node receipt")
    if project.get("abi") == "4thgraph.project-contract/1":
        expected = "yns-paired-lease-fixture" if profile == "auction_lease" else "yns-paired-auction-fixture"
        if project.get("profile") != expected:
            raise ValueError("contract package and node receipt use different auction profiles")
        contract = ProjectContract(manifest, digest)
    else:
        component = project["components"][profile]
        contract_path = checked_file(manifest.parent, component["contract"])
        contract = ProjectContract(contract_path, component["contract"]["sha256"])
    artifacts = receipt["accepted"]
    transactions = {name: tx.Transaction.parse(bytes.fromhex(row["transaction_hex"]))
                    for name, row in artifacts.items()}
    if any(transaction.txid() != artifacts[name]["txid"] for name, transaction in transactions.items()):
        raise ValueError("receipt transaction IDs do not match the raw bytes")
    by_outpoint_txid = {transaction.txid_wire(): (transaction, artifacts[name]["height"])
                        for name, transaction in transactions.items()}

    def check_outputs(parent):
        for i in (0, 1):
            out = parent.outputs[i]
            parameters = {slot["name"]: out.script[slot["offset"]:slot["offset"] + slot["length"]].hex()
                          for slot in contract.package["parameters"]}
            template = contract.package["profile"] + "@" + contract.package["template_version"]
            if contract.build_lock(template, parameters) != out.script:
                raise ValueError("build_lock differs from the confirmed paired output")

    checked = []
    for label, previous, path in (("bid_one", "open", "bid"), ("bid_two", "bid_one", "bid"),
                                  ("settle", "bid_two", "settle")):
        actual = transactions[label]
        parent = transactions[previous]
        check_outputs(parent)
        unsigned = replace(actual, inputs=tuple(replace(txin, script=b"") for txin in actual.inputs))
        assembled = unsigned
        for i in (0, 1):
            if contract.recognize(parent, i)["status"] != "Match":
                raise ValueError("recognize rejected a confirmed paired output")
            prepared = contract.prepare(parent, unsigned, i, path)
            result = contract.call("assemble_unlock", {
                **contract.request(parent, unsigned, i, path), "prepared": prepared, "authorizations": [],
            })
            if result["status"] != "Assembled":
                raise ValueError(f"assembly rejected {label} input {i}: {result}")
            assembled = assembled.with_script(i, bytes.fromhex(result["unlock"]))

        parents = [parent.serialize().hex()]
        parent_heights = [artifacts[previous]["height"]] * 2
        funding_request = None
        if path == "bid":
            funding_input = unsigned.inputs[2]
            funded = by_outpoint_txid.get(funding_input.txid)
            if funded is None:
                raise ValueError("the actual funding transaction is missing from the receipt")
            funding_parent, funding_height = funded
            parents.append(funding_parent.serialize().hex())
            parent_heights.append(funding_height)
            spend_parents = (parents[0], parents[0], parents[1])
            offset = contract.package["paths"][path]["script_code_offset"]
            spec = {
                "version": unsigned.version, "locktime": unsigned.locktime,
                "inputs": [{"previous_transaction_hex": raw, "vout": txin.vout, "sequence": txin.sequence,
                            **({"script_code_offset": offset} if i < 2 else {})}
                           for i, (txin, raw) in enumerate(zip(unsigned.inputs, spend_parents, strict=True))],
                "outputs": [{"satoshis": output.value, "script_hex": output.script.hex()}
                            for output in unsigned.outputs],
            }
            wallet_candidate = build(spec, checkout)
            if wallet_candidate["unsigned_transaction_hex"] != unsigned.serialize().hex():
                raise ValueError("wallet and WASM inputs do not use the same frozen candidate")
            funding_request = wallet_candidate["signing_requests"][2]
            funding_unlock = actual.inputs[2].script if funding_signer is None else funding_signer(funding_request)
            assembled = assembled.with_script(2, funding_unlock)
        if assembled.serialize() != actual.serialize():
            raise ValueError(f"assembled {label} differs from the node-confirmed transaction")
        spend = {
            "schema": "4thgraph.spend-request/1", "transaction_hex": assembled.serialize().hex(),
            "parents": parents, "utxo_heights": parent_heights, "activation_height": 2,
            "spend_height": artifacts[label]["height"],
        }
        outcome = validate_spend(spend)
        if outcome["status"] != "accepted":
            raise ValueError(f"chain-gang did not accept assembled {label}: {outcome}")
        if path == "bid":
            unsigned_funding = assembled.with_script(2, b"")
            result = validate_spend({**spend, "transaction_hex": unsigned_funding.serialize().hex()})
            if result["status"] != "rejected":
                raise ValueError(f"chain-gang accepted {label} without the wallet's funding signature")
        last = unsigned.outputs[-1]
        changed = replace(unsigned, outputs=unsigned.outputs[:-1] + (replace(last, script=last.script + b"\x00"),))
        try:
            contract.prepare(parent, changed, 0, path)
        except ContractError as error:
            if error.status != "InvalidSuccessor":
                raise
        else:
            raise ValueError(f"WASM accepted an altered {label} output")
        checked.append({"operation": path, "txid": actual.txid(), "bytes": len(actual.serialize()),
                        "witness_bytes": [len(txin.script) for txin in actual.inputs],
                        "witnesses_match": True, "altered_output_rejected": True,
                        **({"funding_request": funding_request, "fresh_funding_signature": funding_signer is not None,
                            "unsigned_funding_rejected": True} if path == "bid" else {})})
    return {"status": "pass", "scope": "WASM-created policy witnesses reproduce three confirmed transactions",
            "checked": checked}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--receipt", required=True, type=Path)
    parser.add_argument("--receipt-sha256", required=True)
    parser.add_argument("--fixture-wallet", action="store_true", help="re-create BID signatures with public regtest keys")
    args = parser.parse_args()
    try:
        signer = fixture_wallet(args.fourthgraph) if args.fixture_wallet else None
        result = replay(args.fourthgraph, args.manifest, args.manifest_sha256, args.receipt, args.receipt_sha256,
                        funding_signer=signer)
    except (OSError, ValueError) as error:
        parser.exit(1, f"auction ABI replay: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
