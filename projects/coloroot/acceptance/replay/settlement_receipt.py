"""Verify a detached current-spend Groth16 proof for an exact ColorRoot output."""

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import push, script_operations
from fourthgraph.bsv.spend import UTXO
from fourthgraph.bsv.transaction import Outpoint, Transaction, blob, hash256, preimage_all

from contract import SIGHASH, BatchSettlementPolicy, SettlementPolicy, open_token_lock, proof_field_hash


@dataclass(frozen=True)
class SettlementVerifier:
    policy: SettlementPolicy | BatchSettlementPolicy
    script_code: bytes
    verifying_key: Path
    vk_sha256: str
    snarkjs: Path
    batch_verifier_lock: bytes | None = None

    def _verifier_lock(self, vin, document) -> bytes:
        if isinstance(self.policy, BatchSettlementPolicy):
            if not self.policy.approves_verifier(Outpoint(vin.txid, vin.vout)):
                raise ValueError("receipt does not spend an approved batch slot")
            lock = self.batch_verifier_lock
            if lock is None:
                raise ValueError("receipt verification needs the locally approved batch verifier lock")
        else:
            companion = Transaction.parse(bytes.fromhex(document["companion_parent"]))
            if vin.txid != companion.txid_wire() or not 0 <= vin.vout < len(companion.outputs):
                raise ValueError("receipt opens a different companion outpoint")
            previous = companion.outputs[vin.vout]
            if previous.value != 0:
                raise ValueError("companion output must have zero satoshis")
            lock = previous.script
        if proof_field_hash(lock) != self.policy.proof_lock_hash:
            raise ValueError("companion output differs from the approved verifier lock")
        return lock

    def verify(self, document, *, expected_outpoint: Outpoint, expected_sats: int, expected_owner: bytes) -> dict:
        """Verify the current spend's proof against a locally selected key."""
        tx = Transaction.parse(bytes.fromhex(document["transaction"]))
        if tx.txid_wire() != expected_outpoint.txid or not 0 <= expected_outpoint.vout < len(tx.outputs):
            raise ValueError("wrong finalized recipient outpoint")
        if document.get("outpoint") != expected_outpoint.text():
            raise ValueError("receipt identifies a different output")
        if len(tx.inputs) not in (3, 4) or len({item.outpoint() for item in tx.inputs}) != len(tx.inputs):
            raise ValueError("wrong settlement input shape or duplicate inputs")
        if any(not item.script for item in tx.inputs):
            raise ValueError("settlement receipt has an unsigned input")
        token = open_token_lock(self.policy, tx.outputs[expected_outpoint.vout])
        if token is None or (token.sats, token.owner_key) != (expected_sats, expected_owner):
            raise ValueError("wrong recipient key or colored satoshis")
        vin = tx.inputs[-1]
        lock = self._verifier_lock(vin, document)
        view = preimage_all(tx, len(tx.inputs) - 1, 0, self.script_code)
        view_digest = hash256(view)
        _check_companion_witness(tx.version, vin.script, lock, view, view_digest)
        statement = self.policy.rule_id + view_digest
        public = [str(int.from_bytes(statement[i:i + 16], "big")) for i in range(0, 64, 16)]
        vk = self.verifying_key.read_bytes()
        if sha256(vk).hexdigest() != self.vk_sha256:
            raise ValueError("local verification key differs from the approved digest")
        with TemporaryDirectory(prefix="colorroot-settlement-receipt-") as scratch:
            paths = [Path(scratch) / f"{name}.json" for name in ("vk", "public", "proof")]
            paths[0].write_bytes(vk)
            paths[1].write_text(json.dumps(public), encoding="utf-8")
            paths[2].write_text(json.dumps(document["proof"]), encoding="utf-8")
            result = subprocess.run([str(self.snarkjs), "groth16", "verify", *map(str, paths)],
                                    check=False, text=True, capture_output=True)
        if result.returncode or "OK!" not in result.stdout:
            raise ValueError("settlement proof did not verify against the exact current spend")
        return {
            "outpoint": expected_outpoint.text(), "colored_sats": token.sats, "owner_key": token.owner_key.hex(),
            "settlement_proof": "verified", "verification_key_sha256": self.vk_sha256,
            "proof_scope": "current-spend-view", "companion_witness": "verified",
            "complete_input_script": "not_run", "recursive_provenance": "not_run", "inclusion": "unknown",
        }


def _check_companion_witness(version, witness, lock, view, view_digest):
    from tx_engine import Context, Script

    fields = tuple(script_operations(witness))
    if (len(fields) != 3 or not 1 <= fields[0][0] <= 75 or fields[0][-1] != SIGHASH
            or fields[1] != push(view) or not 1 <= fields[2][0] <= 78):
        raise ValueError("companion witness differs from the current spend")
    if chain_metadata()["commit"] != CONTEXT_PIN:
        raise ValueError(f"expected pinned chain-gang {CONTEXT_PIN}")
    context = Context(Script.parse(blob(witness)), lock_script=Script.parse(blob(lock)),
                      tx_version=version, z=view_digest)
    if not context.evaluate(quiet=True) or context.get_stack().size() != 1:
        raise ValueError("companion witness did not verify under the approved lock")


def make_receipt(tx: Transaction, vout: int, companion: UTXO, proof_document: dict,
                 *, include_companion_parent: bool = True) -> dict:
    if not 0 <= vout < len(tx.outputs):
        raise ValueError("receipt output index is out of range")
    receipt = {
        "outpoint": Outpoint(tx.txid_wire(), vout).text(),
        "transaction": tx.serialize().hex(),
        "proof": proof_document,
    }
    if include_companion_parent:
        receipt["companion_parent"] = companion.parent.serialize().hex()
    return receipt


def parse_outpoint(text):
    txid, separator, vout = text.partition(":")
    if len(txid) != 64 or not separator or not vout.isdecimal() or not 0 <= int(vout) < 2**32:
        raise ValueError("expected txid:vout")
    return Outpoint(bytes.fromhex(txid)[::-1], int(vout))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--profile", type=Path, required=True, help="locally trusted settlement profile")
    parser.add_argument("--vk", type=Path, required=True)
    parser.add_argument("--batch-verifier-lock", type=Path, help="locally provisioned verifier lock for the batch profile")
    parser.add_argument("--snarkjs", type=Path, required=True)
    parser.add_argument("--expected-outpoint", required=True, type=parse_outpoint)
    parser.add_argument("--expected-sats", required=True, type=int)
    parser.add_argument("--expected-owner", required=True, type=bytes.fromhex)
    args = parser.parse_args()
    profile = json.loads(args.profile.read_bytes())
    if "verifier_funding_txid" in profile or "verifier_slots" in profile:
        from lineage import load_policy

        if args.batch_verifier_lock is None:
            parser.error("the batch profile requires the locally approved verifier lock")
        policy = load_policy(args.profile)
    else:
        policy = SettlementPolicy(parse_outpoint(profile["issuance_anchor"]), bytes.fromhex(profile["policy_sha256"]),
                                  bytes.fromhex(profile["companion_script_field_sha256"]))
    batch_lock = args.batch_verifier_lock.read_bytes() if args.batch_verifier_lock else None
    verifier = SettlementVerifier(policy, bytes.fromhex(profile["companion_script_code"]),
                                  args.vk, profile["verification_key_sha256"], args.snarkjs.resolve(),
                                  batch_verifier_lock=batch_lock)
    result = verifier.verify(json.loads(args.receipt.read_bytes()), expected_outpoint=args.expected_outpoint,
                             expected_sats=args.expected_sats, expected_owner=args.expected_owner)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
