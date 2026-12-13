"""Check Forth constructors against complete holder witnesses and TxOuts in the archives."""

from dataclasses import replace
import json
import lzma
from pathlib import Path
import unittest

from fourthgraph.bsv.script import script_operations
from projects.coloroot.protocol.spend import UTXO
from fourthgraph.bsv.transaction import Outpoint, Transaction
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.compiler.source import evaluate

from projects.coloroot.protocol.token import (
    BATCH_TAG, SIGHASH, TAG, BatchSettlementPolicy, SettlementPolicy, script_code, token_output,
    token_signing_request, token_unlock,
)


PROJECT = Path(__file__).resolve().parents[1]
LIFECYCLE = ("payment", "respend", "split", "left", "right", "merge")
PAYMENTS = {
    "v0.1.1": LIFECYCLE,
    "v0.1.3": LIFECYCLE,
    "v0.1.4": ("payment", "respend", "hop-3", "hop-4", "hop-5"),
}


class ConstructorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        forth = PROJECT / "forth"
        cls.token_builder = ScriptBuilder.from_file(forth / "token-constructor.fth")
        cls.holder_builder = ScriptBuilder.from_file(forth / "holder-constructor.fth")
        cls.archives = {}
        for version in PAYMENTS:
            archive = PROJECT / "versions" / version
            profile = json.loads((archive / "settlement-profile.json").read_bytes())
            txid, _, vout = profile["issuance_anchor"].partition(":")
            anchor = Outpoint(bytes.fromhex(txid)[::-1], int(vout))
            rule = bytes.fromhex(profile["policy_sha256"])
            verifier_hash = bytes.fromhex(profile["companion_script_field_sha256"])
            batched = "verifier_funding_txid" in profile
            if batched:
                commitment = bytes.fromhex(profile["verifier_funding_txid"])[::-1]
                policy = BatchSettlementPolicy(anchor, rule, commitment, verifier_hash)
            else:
                commitment = verifier_hash
                policy = SettlementPolicy(anchor, rule, verifier_hash)
            identity_args = (BATCH_TAG if batched else TAG, anchor.txid, anchor.vout, rule, commitment)
            cases = json.loads((archive / "regtest.json").read_bytes())["cases"]
            transactions = json.loads(lzma.decompress((archive / "transactions.json.xz").read_bytes()))
            raw = {bytes.fromhex(txid)[::-1]: bytes.fromhex(value) for txid, value in transactions.items()}
            cls.archives[version] = (policy, script_code(batched=batched), identity_args, cases, raw)

    def build_bytes(self, entry, *args):
        result, = evaluate(self.token_builder.words[entry], *args)
        return result

    def test_identity_token_locks_and_full_serialized_outputs_match_archives(self):
        for version, labels in PAYMENTS.items():
            policy, code, identity_args, cases, raw = self.archives[version]
            identity = self.build_bytes("cr-token-identity", *identity_args)
            self.assertEqual(identity, policy.identity())
            for label in ("issuance", *labels):
                tx = Transaction.parse(raw[bytes.fromhex(cases[label]["txid"])[::-1]])
                for vout, archived in enumerate(tx.outputs[:2 if label == "split" else 1]):
                    with self.subTest(version=version, case=label, vout=vout):
                        self.assertEqual(identity, archived.script[2:105])
                        holder = archived.script[105:138]
                        self.assertEqual(self.token_builder.emit("cr-token-lock", identity, holder, code), archived.script)
                        self.assertEqual(self.build_bytes("cr-token-output", archived.value, identity, holder, code),
                                         archived.serialize())
                        if label == "issuance":
                            self.assertEqual(self.build_bytes("cr-issuance-output", identity, holder, code),
                                             archived.serialize())
                        self.assertEqual(token_output(policy, holder, archived.value).serialize(), archived.serialize())

    def test_complete_forth_holder_scriptsigs_match_each_actual_vin(self):
        for version, labels in PAYMENTS.items():
            policy, _, _, cases, raw = self.archives[version]
            entry = "cr03-holder-unlock" if isinstance(policy, BatchSettlementPolicy) else "cr02-holder-unlock"
            for label in labels:
                tx = Transaction.parse(raw[bytes.fromhex(cases[label]["txid"])[::-1]])
                draft = replace(tx, inputs=tuple(replace(txin, script=b"") for txin in tx.inputs))
                previous = tuple(UTXO(Transaction.parse(raw[vin.txid]), vin.vout) for vin in tx.inputs)
                self.assertEqual(len(previous) - 2, 2 if label == "merge" else 1)
                for vin, txin in enumerate(tx.inputs[:-2]):
                    with self.subTest(version=version, case=label, vin=vin):
                        request = token_signing_request(draft, vin, previous, policy)
                        signature = tuple(script_operations(txin.script))[-2]
                        self.assertEqual(signature[0], len(signature) - 1)
                        self.assertEqual(signature[-1], SIGHASH)
                        der = signature[1:-1]
                        self.assertEqual(self.holder_builder.emit(entry, *request.witness_data, der), txin.script)
                        self.assertEqual(token_unlock(request, der), txin.script)

    def test_forth_rejects_invalid_amount_tag_and_holder_encoding(self):
        policy, code, _, cases, raw = self.archives["v0.1.3"]
        tx = Transaction.parse(raw[bytes.fromhex(cases["issuance"]["txid"])[::-1]])
        holder = tx.outputs[0].script[105:138]
        identity = policy.identity()
        invalid = (
            ("negative satoshis", -1, identity, holder),
            ("zero satoshis", 0, identity, holder),
            ("one above supply", 10_001, identity, holder),
            ("unknown tag", 1, b"CR\x04" + identity[3:], holder),
            ("short holder", 1, identity, holder[:-1]),
            ("wrong holder prefix", 1, identity, b"\x04" + holder[1:]),
        )
        for description, sats, asset, key in invalid:
            with self.subTest(case=description), self.assertRaises(ValueError):
                self.build_bytes("cr-token-output", sats, asset, key, code)
        with self.assertRaisesRegex(ValueError, "compressed holder key"):
            token_output(policy, b"\x02" + b"\xff" * 32, 1)

    def test_forth_requires_exact_code_for_each_covenant_edition(self):
        for version, other in (("v0.1.1", "v0.1.3"), ("v0.1.3", "v0.1.1")):
            policy, code, _, cases, raw = self.archives[version]
            tx = Transaction.parse(raw[bytes.fromhex(cases["issuance"]["txid"])[::-1]])
            holder = tx.outputs[0].script[105:138]
            modified = code[:-1] + bytes([code[-1] ^ 1])
            for name, suffix in (("other edition", self.archives[other][1]), ("one changed byte", modified)):
                with self.subTest(version=version, mutation=name), self.assertRaises(ValueError):
                    self.token_builder.emit("cr-token-lock", policy.identity(), holder, suffix)


if __name__ == "__main__":
    unittest.main()
