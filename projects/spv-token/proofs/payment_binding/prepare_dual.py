"""Prepare the mined dual-issuance merge and both exact predecessor proofs."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from prepare_lineage import outpoint, read, save
from proof_lineage import ACTIVE_STATE, POLICY_SCHEMA, parse_outpoint, token_state
from shared.transaction import Transaction, hash256
from spv_payment import RegtestHeaderChain
from wallet_receipt import BlockInclusion


def mined_transaction(evidence, report, name):
    case = report["cases"][name]
    request = read(evidence / case["spend_request"])
    raw = bytes.fromhex(request["transaction_hex"])
    tx = Transaction.parse(raw)
    if tx.txid() != case["txid"] or tx.txid() != report["node"]["transactions"][name]["txid"]:
        raise ValueError(f"{name} differs from the exact mined transaction")
    return tx, raw


def selected_inclusion(evidence, report, name, view_name, txid):
    view = read(evidence / report["wallet_views"][view_name])
    heights = RegtestHeaderChain(tuple(bytes.fromhex(header) for header in view["headers"]))
    mined = report["node"]["transactions"][name]
    height = mined["height"]
    header = heights.headers[height]
    proof = view["proof"]
    block = hash256(header)[::-1].hex()
    if block != mined["blockhash"] or block != proof["block_hash"]:
        raise ValueError(f"{name} does not match the selected isolated node block")
    branch = BlockInclusion(header, height, proof["index"], proof["leaf_count"],
                            tuple(bytes.fromhex(item) for item in proof["siblings"]))
    branch.verify(txid)
    return ({"height": height, "header": header.hex(), **{key: proof[key] for key in ("index", "leaf_count", "siblings")}},
            {"network": "regtest", "height": height, "block_hash": block})


def prepare(evidence, output):
    report = read(evidence / "continuing-proof-report.json")
    profile = report["profile"]
    profile_hash = bytes.fromhex(report["profile_sha256"])
    if (report["chain_inclusion"] != "isolated-regtest-confirmed" or profile["approval"] != "test-only"
            or profile["issuance_right_count"] != 2 or profile["issued_units"] != 70 or profile["state_encoding"] != ACTIVE_STATE
            or sha256(json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()).digest() != profile_hash):
        raise ValueError("expected the pinned mined dual-issuance Demo-70 policy")
    anchor, anchor_vout = parse_outpoint(report["approved_anchor"])
    rights, rights_raw = mined_transaction(evidence, report, "genesis-right")
    mints = [mined_transaction(evidence, report, f"authorized-mint-{side}") for side in ("a", "b")]
    right_hashes = [sha256(item.serialize()).digest() for item in rights.outputs]
    mint_hashes = [sha256(tx.outputs[0].serialize()).digest() for tx, _ in mints]
    code = bytes.fromhex(report["token_code_sha256"])
    verifier = bytes.fromhex(report["verifier_sha256"])
    linked = read(evidence / "merge/same-spend-lock-build.json")
    merge_script = bytes.fromhex(linked["artifact"]["script_hex"])
    if (len(merge_script) != report["merge"]["verifier_bytes"] or
            sha256(b"\xfe" + len(merge_script).to_bytes(4, "little") + merge_script).hexdigest()
            != report["merge"]["verifier_script_field_sha256"]):
        raise ValueError("merge proof companion differs from the mined profile")
    merge_verifier = sha256(merge_script).digest()
    policy_hash = sha256(b"4thGraph/demo70/dual-lineage-policy/v1\0" + profile_hash
                         + anchor + anchor_vout.to_bytes(4, "little") + b"".join(right_hashes + mint_hashes)
                         + code + verifier + merge_verifier).digest()
    policy = {"profile_sha256": list(profile_hash), "anchor": outpoint(anchor, anchor_vout),
              "right_outputs": [list(item) for item in right_hashes], "mint_outputs": [list(item) for item in mint_hashes],
              "token_code_sha256": list(code), "transfer_verifier_sha256": list(verifier),
              "merge_verifier_sha256": list(merge_verifier)}
    output.mkdir()
    save(output / "policy.json", policy)
    save(output / "wallet-policy.json", {"schema": POLICY_SCHEMA, "network": "regtest", "state_encoding": ACTIVE_STATE,
         "profile": profile, "profile_sha256": profile_hash.hex(), "issuance_right_count": 2,
         "anchor": report["approved_anchor"], "token_code_sha256": code.hex(),
         "verifier_lock_sha256": verifier.hex(), "merge_verifier_lock_sha256": merge_verifier.hex(), "chronicle_activation_height": 2})
    (output / "right.wire").write_bytes(rights_raw)

    def prove_expected(name, tx, raw, directory, mask, token_inputs, expectations, view_name):
        directory.mkdir()
        (directory / "transaction.wire").write_bytes(raw)
        public = []
        inclusion, checkpoint = selected_inclusion(evidence, report, name, view_name, tx.txid_wire())
        save(directory / "inclusion.json", inclusion)
        save(directory / "checkpoint.json", checkpoint)
        for vout, (item, expected) in enumerate(zip(tx.outputs, expectations, strict=True)):
            state = token_state(item, code, managed=False, active_only=True)
            if (expected["outpoint"] != f"{tx.txid()}:{vout}" or state["owner"] != expected["owner"]
                    or state["units"] != expected["units"]):
                raise ValueError(f"{name} differs from the expected holder and units")
            coin = {"outpoint": outpoint(tx.txid_wire(), vout), "owner": list(bytes.fromhex(state["owner"])),
                    "units": state["units"], "frozen": False, "satoshis": item.value,
                    "output_sha256": list(sha256(item.serialize()).digest())}
            public.append(coin)
            save(directory / f"recipient-{vout}.json", {"policy_sha256": list(policy_hash),
                 **{key: coin[key] for key in ("outpoint", "owner", "units", "frozen")}})
            save(directory / f"wallet-expect-{vout}.json", {"kind": "token", "outpoint": expected["outpoint"],
                 "owner": state["owner"], "units": state["units"], "frozen": False})
        save(directory / "expect.json", {"policy_sha256": list(policy_hash), "right_mask": mask,
             "token_inputs": [outpoint(item.txid, item.vout) for item in tx.inputs[:token_inputs]], "outputs": public})

    for index, (side, (_, mint_raw)) in enumerate(zip(("a", "b"), mints, strict=True)):
        name = f"transfer-{side}"
        tx, raw = mined_transaction(evidence, report, name)
        directory = output / side
        prove_expected(name, tx, raw, directory, 1 << index, 1, [report["merge_inputs"][index]], name)
        (directory / "mint.wire").write_bytes(mint_raw)
        (directory / "split.wire").write_bytes(mined_transaction(evidence, report, f"split-{side}")[1])
    tx, raw = mined_transaction(evidence, report, "merge")
    prove_expected("merge", tx, raw, output / "merge", 3, 2, report["merge"]["outputs"], "merge-recipient")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        prepare(args.evidence, args.output)
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"prepare dual lineage: {error}\n")
