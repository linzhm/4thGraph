"""Prepare independent wire and signing expectations for a mined Demo-70 payment."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from managed_lifecycle import companion_funding, funding_lock
from proof_lineage import token_state
from shared.transaction import Transaction, hash256, preimage_all
from testnet_rpc import verify_probe


def read(path):
    return json.loads(path.read_bytes())


def prepare(policy, request, material, receipt, checkpoint, vout, output):
    if policy["network"] != "regtest" or checkpoint["network"] != "regtest" or policy["profile"]["approval"] != "test-only":
        raise ValueError("expected the checked managed regtest policy and a selected checkpoint")
    inclusion = verify_probe(receipt, bytes.fromhex(receipt["header"]), checkpoint["height"])
    if (inclusion["block_hash"] != checkpoint["block_hash"] or request["spend_height"] != inclusion["height"]
            or request["transaction_hex"] != receipt["raw"]):
        raise ValueError("signed payment differs from the selected included transaction")
    raw = bytes.fromhex(receipt["raw"])
    tx = Transaction.parse(raw)
    if len(tx.inputs) != 2 or len(request["parents"]) != 2 or not 0 <= vout < len(tx.outputs):
        raise ValueError("expected an exact output in a two-input managed payment")
    parents = [Transaction.parse(bytes.fromhex(encoded)) for encoded in request["parents"]]
    for slot, parent in zip(tx.inputs, parents, strict=True):
        if slot.txid != parent.txid_wire() or slot.vout >= len(parent.outputs):
            raise ValueError("payment input does not match its actual direct parent")
    signed, satoshis = companion_funding(policy)
    _, script_code = funding_lock(parents[1], bytes.fromhex(policy["verifier_lock_sha256"]), signed=signed, satoshis=satoshis)
    policy_hash = bytes.fromhex(policy["profile_sha256"])
    sighash = hash256(preimage_all(tx, 1, satoshis, script_code))
    statement = policy_hash + sighash
    signals = [str(int.from_bytes(statement[i:i + 16], "big")) for i in range(0, 64, 16)]
    if signals != material["proof"]["public_signals"]:
        raise ValueError("the recorded spend proof has a different public statement")

    def outpoint(txid, index):
        return {"txid_wire": list(txid), "vout": index}

    selected = tx.outputs[vout]
    parameters = {"policy_sha256": list(policy_hash), "vout": vout, "verifier_satoshis": satoshis,
                  "verifier_script_code": list(script_code)}
    expectation = {"policy_sha256": list(policy_hash), "selected_output": outpoint(tx.txid_wire(), vout),
                   "output_sha256": list(sha256(selected.serialize()).digest()),
                   "token_input": outpoint(tx.inputs[0].txid, tx.inputs[0].vout),
                   "verifier_input": outpoint(tx.inputs[1].txid, tx.inputs[1].vout),
                   "verifier_satoshis": satoshis, "verifier_script_code_sha256": list(sha256(script_code).digest()),
                   "verifier_forkid_all": list(sighash)}
    wire_measurement = {"inclusion": inclusion, "outpoint": f"{tx.txid()}:{vout}", "wire_bytes": len(raw),
                        "double_sha256_blocks": (len(raw) + 9 + 63) // 64 + 1,
                        "token_input_unlocking_bytes": len(tx.inputs[0].script),
                        "verifier_input_unlocking_bytes": len(tx.inputs[1].script),
                        "verifier_funding_wire_bytes": len(parents[1].serialize()),
                        "token": token_state(selected, bytes.fromhex(policy["token_code_sha256"]), managed=True)}
    output.mkdir()
    (output / "payment.wire").write_bytes(raw)
    for name, record in (("parameters", parameters), ("expected", expectation), ("source", wire_measurement)):
        (output / f"{name}.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("policy", "request", "material", "receipt", "checkpoint", "output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    parser.add_argument("--vout", required=True, type=int)
    args = parser.parse_args()
    try:
        prepare(read(args.policy), read(args.request), read(args.material), read(args.receipt), read(args.checkpoint), args.vout, args.output)
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"payment binding fixture: {error}\n")
