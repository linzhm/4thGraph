"""Rebuild archived BID and SETTLE transactions with the current project ABI.

This offline replay does not independently authenticate historic chain confirmation.
"""

import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from fourthgraph.bsv import transaction as tx
from fourthgraph.bsv.native_payments import p2pk_lock
from fourthgraph.bsv.script import push

ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141


def read_approved(path, digest):
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"{Path(path).name} differs from the approved digest")
    return json.loads(raw)


def fixture_wallet():
    """Sign only with the public deterministic fixture funding keys."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, utils
    keys = {}
    for scalar in (20, 21):
        key = ec.derive_private_key(scalar, ec.SECP256K1())
        public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint)
        keys[p2pk_lock(public).hex()] = key
    def sign(request):
        signer = keys.get(request["previous_output_script_hex"])
        if signer is None or request["sighash"] != 0x41:
            raise ValueError("fixture wallet does not control this funding output or signing mode")
        sig = signer.sign(bytes.fromhex(request["digest_hex"]), ec.ECDSA(utils.Prehashed(hashes.SHA256()), deterministic_signing=True))
        r, s = utils.decode_dss_signature(sig)
        return push(utils.encode_dss_signature(r, min(s, ORDER - s)) + b"\x41")
    return sign


def replay(manifest, digest, receipt_path, receipt_digest, *, funding_signer=None):
    from fourthgraph.bsv.spend_validation import validate_spend
    from fourthgraph.workflow.project_contract import ContractError, ProjectContract

    manifest = Path(manifest).resolve()
    project = read_approved(manifest, digest)
    receipt = read_approved(receipt_path, receipt_digest)
    if receipt.get("schema") != "yns.lease-lifecycle-regtest/1":
        raise ValueError("expected the paired Lease node receipt")
    if (project.get("abi") != "4thgraph.project-contract"
            or project.get("profile") != "yns-paired-lease-fixture"):
        raise ValueError("expected the namespace paired-Lease project package")
    contract = ProjectContract(manifest, digest)
    expected_sha = "d7bd1e9406dc974f8dff765a4796cbb84810f35003e658a7cb8874b926163d17"
    if sha256(contract.template).hexdigest() != expected_sha:
        raise ValueError("paired template differs from the historical fixture")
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
            if contract.build_script_pubkey(template, parameters) != out.script:
                raise ValueError("build_script_pubkey differs from the archived paired output")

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
            # An otherwise identical parent with a different txid cannot fund this candidate.
            wrong_parent = replace(parent, locktime=parent.locktime ^ 1)
            try:
                contract.prepare(wrong_parent, unsigned, i, path)
            except ContractError as error:
                if error.status != "CandidateMismatch":
                    raise
            else:
                raise ValueError(f"{label} accepted a different previous transaction")
            request = contract.request(parent, unsigned, i, path)
            stale = {**prepared, "candidate": "00" * 32}
            result = contract.call("build_script_sig", {**request, "prepared": stale, "authorizations": []})
            if result.get("status") != "CandidateMismatch":
                raise ValueError(f"stale prepared accepted: {result}")
            if path == "bid":
                changed_input = replace(unsigned.inputs[2], sequence=0xFFFFFFFE)
                changed_tx = replace(unsigned, inputs=(*unsigned.inputs[:2], changed_input))
                contract.prepare(parent, changed_tx, i, path)
                changed_request = contract.request(parent, changed_tx, i, path)
                result = contract.call("build_script_sig", {**changed_request, "prepared": prepared, "authorizations": []})
                if result.get("status") != "CandidateMismatch":
                    raise ValueError(f"prepared data from an earlier candidate was accepted: {result}")
            witness = contract.build_script_sig(parent, unsigned, i, path)
            if witness != actual.inputs[i].script:
                raise ValueError(f"{label} witness differs from archive")
            assembled = assembled.with_script(i, witness)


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
            funding_prev = funding_parent.outputs[funding_input.vout]
            preimage = tx.preimage_forkid(unsigned, 2, funding_prev.value, funding_prev.script, 0x41)
            funding_request = {"previous_output_script_hex": funding_prev.script.hex(), "sighash": 0x41,
                               "digest_hex": tx.hash256(preimage).hex()}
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
                        "transaction_hex": assembled.serialize().hex(), "parents": parents, "utxo_heights": parent_heights,
                        "spend_height": artifacts[label]["height"], "witnesses_match": True,
                        "stale_prepared_rejected": True, "wrong_parent_rejected": True, "altered_output_rejected": True,
                        **({"funding_request": funding_request, "fresh_funding_signature": funding_signer is not None,
                            "unsigned_funding_rejected": True} if path == "bid" else {})})
    return {"status": "pass", "scope": "offline current ABI and input-Script replay of archived transaction bytes",
            "template_sha256": expected_sha, "checked": checked}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--receipt", required=True, type=Path)
    parser.add_argument("--receipt-sha256", required=True)
    parser.add_argument("--fixture-wallet", action="store_true", help="re-create BID signatures with public regtest keys")
    args = parser.parse_args()
    try:
        signer = fixture_wallet() if args.fixture_wallet else None
        result = replay(args.manifest, args.manifest_sha256, args.receipt, args.receipt_sha256,
                        funding_signer=signer)
    except (OSError, ValueError) as error:
        parser.exit(1, f"auction ABI replay: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
