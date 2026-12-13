"""Verify portable managed Demo-70 receipts under local approval."""

from hashlib import file_digest, sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from lifecycle import integer, public_key, wire
from proof_lineage import ACTIVE_STATE, MANAGED_STATE, POLICY_SCHEMA, parse_outpoint
from wallet_receipt import BlockInclusion


MAX_PROOF_BYTES = 32 * 1024 * 1024
APPROVAL_SCHEMA = "spv-token.demo70-recursive-approval/1"


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def proof_data(path):
    with path.open("rb") as source:
        proof = source.read(MAX_PROOF_BYTES + 1)
    if not 0 < len(proof) <= MAX_PROOF_BYTES:
        raise ValueError("recursive receipt exceeds its supported size")
    return proof.hex()


def verify_recursive(policy, expected, evidence, approval, verifier):
    dual = policy["state_encoding"] == ACTIVE_STATE and policy.get("issuance_right_count") == 2
    continuation = "merge_image_id" in approval
    if (approval["schema"] != APPROVAL_SCHEMA or policy["schema"] != POLICY_SCHEMA or policy["network"] != "regtest"
            or not (dual or policy["state_encoding"] == MANAGED_STATE) or (continuation and not dual)):
        raise ValueError("recursive receipts require an approved Demo-70 regtest deployment")
    if digest(policy) != wire(approval["deployment_sha256"], 32).hex():
        raise ValueError("deployment differs from the locally approved recursive policy")
    if (digest(policy["profile"]) != wire(policy["profile_sha256"], 32).hex()
            or policy["profile"]["approval"] != "test-only"):
        raise ValueError("invalid local Demo-70 test profile")
    if expected["kind"] != "token" or type(expected["frozen"]) is not bool or (dual and expected["frozen"]):
        raise ValueError("expected an exact token output and freeze state")
    txid, vout = parse_outpoint(expected["outpoint"])
    owner = public_key(expected["owner"])
    units = integer(expected["units"], minimum=1, maximum=70)
    frozen = expected["frozen"]
    selected = evidence["checkpoint"]
    opening = evidence["inclusion"]
    height = integer(opening["height"], maximum=(1 << 32) - 1)
    if selected["network"] != policy["network"] or integer(selected["height"]) != height:
        raise ValueError("recursive receipt is outside the locally selected checkpoint")
    branch = BlockInclusion(wire(opening["header"], 80), height, opening["index"], opening["leaf_count"],
                            tuple(wire(sibling, 32) for sibling in opening["siblings"]))
    block_hash = branch.block_hash()[::-1].hex()
    if block_hash != wire(selected["block_hash"], 32).hex():
        raise ValueError("recursive receipt differs from the locally selected block")
    branch.verify(txid)

    verifier = verifier.resolve()
    with verifier.open("rb") as source:
        if file_digest(source, "sha256").digest() != wire(approval["verifier_sha256"], 32):
            raise ValueError("recursive verifier differs from the locally approved executable")
    image = wire(approval["image_id"], 32).hex()
    statement = {"policy_sha256": list(wire(approval["lineage_policy_sha256"], 32)),
                 "outpoint": {"txid_wire": list(txid), "vout": vout}, "owner": list(owner),
                 "units": units, "frozen": frozen}
    proof = wire(evidence["proof"])
    if not 0 < len(proof) <= MAX_PROOF_BYTES:
        raise ValueError("recursive receipt exceeds its supported size")
    with TemporaryDirectory(prefix="spv-token-receipt-") as directory:
        statement_path = Path(directory) / "expect.json"
        proof_path = Path(directory) / "lineage.receipt"
        statement_path.write_text(json.dumps(statement), encoding="utf-8")
        proof_path.write_bytes(proof)
        if continuation:
            backend = ["verify-continuing-coin", image, wire(approval["merge_image_id"], 32).hex()]
        else:
            backend = ["verify-dual-coin" if dual else "verify-received-lineage", image]
        checked = subprocess.run([verifier, *backend, statement_path, proof_path],
                                 capture_output=True, check=False)
    if checked.returncode:
        raise ValueError("recursive proof did not verify under the locally approved statement")
    verified = json.loads(checked.stdout)
    coin = verified["coin"]
    if verified["verified"] is not True or any(coin[field] != statement[field]
                                                for field in ("outpoint", "owner", "units", "frozen")):
        raise ValueError("recursive verifier did not authenticate the expected token output")
    output_hash = bytes(coin["output_sha256"])
    if len(output_hash) != 32:
        raise ValueError("recursive verifier did not authenticate a serialized output digest")
    return {"network": policy["network"], "kind": "token", "outpoint": f"{txid[::-1].hex()}:{vout}",
            "owner": owner.hex(), "units": units, "frozen": frozen, "proof": "verified",
            "profile_sha256": policy["profile_sha256"], "asset_id": wire(policy["profile"]["asset_id"], 32).hex(),
            "output_sha256": output_hash.hex(), "included_height": height, "receipt_block": block_hash,
            "stages": [{"replay_height": height}], "ancestor_transactions_replayed": 0}
