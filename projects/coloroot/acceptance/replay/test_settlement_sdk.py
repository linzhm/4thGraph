"""Replay detached signing and assembly against the actual CR02 and CR03 archives."""

from dataclasses import replace
import json
import lzma
from pathlib import Path
import unittest

from ecdsa import SECP256k1, VerifyingKey
from ecdsa.util import sigdecode_der, sigencode_der

from fourthgraph.bsv.script import script_operations
from projects.coloroot.protocol.spend import UTXO
from fourthgraph.bsv.transaction import Transaction

from lineage import load_policy
from prover import Build, ProofMaterial, ProofTools
from settlement_sdk import prepare_settlement


ARCHIVES = Path(__file__).resolve().parents[2] / "versions"


def _push_data(operation):
    marker = operation[0]
    return operation[1 if marker <= 75 else (2, 3, 5)[marker - 76]:]


class SettlementSdkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archives = {}
        for version in ("v0.1.1", "v0.1.3"):
            archive = ARCHIVES / version
            txs = json.loads(lzma.decompress((archive / "transactions.json.xz").read_bytes()))
            cls.archives[version] = (
                archive,
                json.loads((archive / "regtest.json").read_bytes())["cases"],
                {bytes.fromhex(key)[::-1]: Transaction.parse(bytes.fromhex(raw)) for key, raw in txs.items()},
            )

    def archived(self, version, name):
        archive, cases, txs = self.archives[version]
        policy = load_policy(archive / "settlement-profile.json")
        profile = json.loads((archive / "settlement-profile.json").read_bytes())
        case = cases[name]
        tx = txs[bytes.fromhex(case["txid"])[::-1]]
        inputs = tuple(UTXO(txs[txin.txid], txin.vout) for txin in tx.inputs)
        tokens, sponsor, companion = inputs[:-2], inputs[-2], inputs[-1]
        code = bytes.fromhex(profile["companion_script_code"])
        tools = ProofTools(archive, archive, archive, archive, archive)
        build = Build(archive, tools, policy.rule_id, 0, companion.output.script, code, policy.proof_lock_hash)
        witnesses = [tuple(map(_push_data, script_operations(txin.script))) for txin in tx.inputs]
        packet = tuple(script_operations(tx.inputs[-1].script))[-1]
        proof = ProofMaterial(witnesses[-1][1], packet, tuple(case["proof_public_signals"]), case["proof_sha256"])
        prepared = prepare_settlement(
            policy=policy, token_inputs=tokens, sponsor=sponsor, companion=companion, token_outputs=tx.outputs[:-1],
            fee_sats=case["fee_sats"], sponsor_key=witnesses[-2][1], companion_key=code[1:34], proof_build=build,
        )
        signatures = {
            "holder_signatures": tuple(witness[-2][:-1] for witness in witnesses[:-2]),
            "sponsor_signature": witnesses[-2][0][:-1],
            "companion_signature": witnesses[-1][0][:-1],
        }
        return tx, prepared, proof, signatures

    def test_assembles_the_exact_archived_payments_and_merges(self):
        for version in self.archives:
            for name in ("payment", "merge"):
                with self.subTest(version=version, name=name):
                    tx, prepared, proof, signatures = self.archived(version, name)
                    self.assertTrue(all(not txin.script for txin in prepared.tx.inputs))
                    self.assertEqual(prepared.tx.outputs, tx.outputs)
                    self.assertEqual(tuple(item.input_index for item in prepared.holder_requests),
                                     tuple(range(len(tx.inputs) - 2)))
                    self.assertEqual(prepared.sponsor_request.input_index, len(tx.inputs) - 2)
                    self.assertEqual(prepared.companion_request.input_index, len(tx.inputs) - 1)
                    self.assertEqual(prepared.finalize(proof=proof, **signatures).serialize(), tx.serialize())

    def test_rejects_wrong_holder_signature_and_other_spend_proof(self):
        _, prepared, proof, signatures = self.archived("v0.1.3", "merge")
        with self.assertRaisesRegex(ValueError, "holder vin 0"):
            prepared.finalize(proof=proof, **{**signatures, "holder_signatures": signatures["holder_signatures"][::-1]})
        with self.assertRaisesRegex(ValueError, "different companion signing view"):
            prepared.finalize(proof=replace(proof, public_signals=("0",) * 4), **signatures)
        _, _, other_proof, _ = self.archived("v0.1.3", "payment")
        with self.assertRaisesRegex(ValueError, "different companion signing view"):
            prepared.finalize(proof=other_proof, **signatures)

    def test_rejects_empty_proof_pushes_with_matching_signals(self):
        _, prepared, proof, signatures = self.archived("v0.1.3", "payment")
        for packet in (b"\x00", b"\x4c\x00", b"\x4d\x00\x00", b"\x4e\x00\x00\x00\x00"):
            with self.subTest(packet=packet), self.assertRaisesRegex(ValueError, "nonempty companion proof push"):
                prepared.finalize(proof=replace(proof, packet=packet), **signatures)

    def test_requires_canonical_low_s_detached_signatures(self):
        _, prepared, proof, signatures = self.archived("v0.1.3", "payment")
        holder = prepared.holder_requests[0]
        low = signatures["holder_signatures"][0]
        order = SECP256k1.order
        r, s = sigdecode_der(low, order)
        high = sigencode_der(r, order - s, order)
        key = VerifyingKey.from_string(holder.public_key, curve=SECP256k1)
        self.assertTrue(key.verify_digest(high, holder.digest, sigdecode=sigdecode_der))
        padded = low[:1] + bytes((low[1] + 1, low[2], low[3] + 1, 0)) + low[4:]
        for signature, error in ((high, "low-S"), (padded, "canonical DER"), (low + b"\x41", "canonical DER")):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, f"holder vin 0.*{error}"):
                prepared.finalize(proof=proof, **{**signatures, "holder_signatures": (signature,)})


if __name__ == "__main__":
    unittest.main()
