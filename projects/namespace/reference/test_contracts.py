"""Exercise approved namespace WASM packages with external fixture signers."""
from dataclasses import replace
from hashlib import new, sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[3]
REFERENCE = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "src"), str(REFERENCE)]
from fourthgraph.bsv import transaction as tx
from fourthgraph.bsv.native_payments import p2pk_lock
from fourthgraph.bsv.script import push
from fourthgraph.bsv.spend_validation import validate_spend
from namespace_project.contracts import NamespaceContracts
from namespace_project.lease import compile_lease
from namespace_project.root import compile_root
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
PAYOUT = bytes.fromhex("4f99bbf75707e44bc2afa65337dece914e817aac")


def key(scalar):
    private = ec.derive_private_key(scalar, ec.SECP256K1())
    public = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint)
    return private, public, new("ripemd160", sha256(public).digest()).digest()


def signature(private, digest):
    encoded = private.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256()), deterministic_signing=True))
    r, s = utils.decode_dss_signature(encoded)
    return utils.encode_dss_signature(r, min(s, ORDER - s)) + b"\x41"


class NamespaceContractsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory(prefix="namespace-contracts-tests-")
        cls.addClassCleanup(cls.temp.cleanup)
        dest = Path(cls.temp.name)
        result = subprocess.run([sys.executable, str(REFERENCE / "build.py"), "--fourthgraph", str(ROOT),
                                 "--lease-output", str(dest / "lease"), str(dest / "paired")],
                                cwd=ROOT, text=True, capture_output=True, check=True)
        manifest = json.loads(result.stdout)
        cls.pair_file, cls.pair_sha = dest / "paired/manifest.json", manifest["paired_lease"]["sha256"]
        cls.lease_file, cls.lease_sha = dest / "lease/manifest.json", manifest["lease"]["sha256"]
        cls.lease = compile_lease(renewal_recipient=PAYOUT)
        cls.program = compile_root(chain_id=bytes(32), payout_hash=PAYOUT, lease_code=cls.lease.code,
                                   credential_amount=22_000)
        cls.api = NamespaceContracts(cls.pair_file, cls.pair_sha, cls.lease_file, cls.lease_sha,
                                     program=cls.program, lease=cls.lease)
        receipt = json.loads((REFERENCE / "fixtures/paired-lease-regtest.json").read_bytes())
        cls.rows = receipt["accepted"]
        cls.transactions = {name: tx.Transaction.parse(bytes.fromhex(row["transaction_hex"]))
                            for name, row in cls.rows.items()}
        cls.by_txid = {value.txid_wire(): value for value in cls.transactions.values()}

    def funding_signer(self, private, calls):
        def sign(parent, candidate, index, digest):
            self.assertTrue(all(not item.script for item in candidate.inputs))
            previous = parent.outputs[candidate.inputs[index].vout]
            self.assertEqual(candidate.inputs[index].txid, parent.txid_wire())
            self.assertEqual(digest, tx.hash256(tx.preimage_forkid(candidate, index, previous.value, previous.script, 0x41)))
            calls.append((index, candidate.serialize()))
            return push(signature(private, digest))
        return sign

    def test_approved_manifests_bind_the_actual_selected_policy(self):
        with self.assertRaises(ValueError):
            NamespaceContracts(self.pair_file, "0" * 64, self.lease_file, self.lease_sha,
                               program=self.program, lease=self.lease)
        wrong_pair = replace(self.program.pair, code=self.program.pair.code + b"\x51")
        with self.assertRaisesRegex(ValueError, "selected namespace policy"):
            NamespaceContracts(self.pair_file, self.pair_sha, self.lease_file, self.lease_sha,
                               program=replace(self.program, pair=wrong_pair), lease=self.lease)
        with self.assertRaisesRegex(ValueError, "selected namespace policy"):
            NamespaceContracts(self.pair_file, self.pair_sha, self.lease_file, self.lease_sha,
                               program=self.program, lease=replace(self.lease, renewal_price=1))

    def test_bid_and_settlement_reproduce_actual_archived_transactions(self):
        for name, previous, path, scalar in (("bid_one", "open", "bid", 20),
                                             ("bid_two", "bid_one", "bid", 21),
                                             ("settle", "bid_two", "settle", None)):
            with self.subTest(name=name):
                actual, parent = self.transactions[name], self.transactions[previous]
                unsigned = replace(actual, inputs=tuple(replace(i, script=b"") for i in actual.inputs))
                self.assertEqual(self.api.recognize_pair(parent, 0)["status"], "Match")
                calls = []
                funding = None if scalar is None else self.by_txid[unsigned.inputs[2].txid]
                prepared = self.api.prepare_pair(parent, unsigned, path, funding_parent=funding)
                self.assertEqual([row["input_index"] for row in prepared], [0, 1])
                self.assertEqual({row["candidate"] for row in prepared}, {sha256(unsigned.serialize()).hexdigest()})
                args = {} if scalar is None else {"funding_parent": funding,
                                                  "funding_signer": self.funding_signer(key(scalar)[0], calls)}
                parents = [parent.serialize().hex()]
                heights = [self.rows[previous]["height"]] * 2
                if funding is not None:
                    parents.append(funding.serialize().hex())
                    heights.append(next(row["height"] for row in self.rows.values() if row["txid"] == funding.txid()))
                def verify(signed):
                    return validate_spend({"schema": "4thgraph.spend-request/1", "transaction_hex": signed.serialize().hex(),
                        "parents": parents, "utxo_heights": heights, "spend_height": self.rows[name]["height"],
                        "activation_height": 2})["status"] == "accepted"
                built = self.api.pair_spend(parent, unsigned, path, verify=verify, **args)
                self.assertEqual(built.serialize(), actual.serialize())
                self.assertEqual(len(calls), int(scalar is not None))
                if calls:
                    self.assertEqual(calls[0], (2, unsigned.serialize()))

    def test_lease_external_signers_bind_both_real_prevouts(self):
        fixture = json.loads((REFERENCE / "fixtures/lease-transactions.json").read_bytes())
        actual = tx.Transaction.parse(bytes.fromhex(fixture["transactions"]["update"]))
        unsigned = replace(actual, inputs=tuple(replace(i, script=b"") for i in actual.inputs))
        owner, payer = key(21), key(23)
        params = {"round": sha256(b"YNS isolated control fixture").hexdigest(), "owner": owner[2].hex(),
                  "zone": sha256(b"initial Zone").hexdigest(), "expiry": (210).to_bytes(4, "little").hex()}
        parent = tx.Transaction((tx.Input(b"\x10" * 32, 0),), (tx.Output(17_000, self.api.lease_lock(params)),))
        funding = tx.Transaction((tx.Input(b"\x20" * 32, 0),),
                                 tuple(tx.Output(20_000, p2pk_lock(payer[1])) for _ in range(3)))
        self.assertEqual(self.api.recognize_lease(parent, 0)["status"], "Match")
        prepared = self.api.prepare_lease(parent, unsigned, "update", owner[1], funding_parent=funding)
        self.assertEqual(prepared["candidate"], sha256(unsigned.serialize()).hexdigest())
        calls = []
        def owner_signer(prev, candidate, index, digest):
            self.assertEqual(prev, parent)
            self.assertEqual(candidate.serialize(), unsigned.serialize())
            self.assertEqual(index, 0)
            calls.append((index, candidate.serialize()))
            return signature(owner[0], digest)
        def verify(signed):
            return validate_spend({"schema": "4thgraph.spend-request/1", "transaction_hex": signed.serialize().hex(),
                "parents": [parent.serialize().hex(), funding.serialize().hex()], "utxo_heights": [111, 100],
                "spend_height": 112, "activation_height": 2})["status"] == "accepted"
        kwargs = dict(owner_signer=owner_signer, funding_parent=funding,
                      funding_signer=self.funding_signer(payer[0], calls))
        built = self.api.lease_spend(parent, unsigned, "update", owner[1], verify=verify, **kwargs)
        self.assertEqual(built.serialize(), actual.serialize())
        self.assertEqual([row[0] for row in calls], [0, 1])
        self.assertTrue(all(row[1] == unsigned.serialize() for row in calls))
        with self.assertRaisesRegex(ValueError, "verification rejected"):
            self.api.lease_spend(parent, unsigned, "update", owner[1], verify=lambda _: False, **kwargs)
        wrong = dict(kwargs, owner_signer=lambda parent, candidate, index, digest: signature(key(22)[0], digest))
        with self.assertRaisesRegex(ValueError, "verification rejected"):
            self.api.lease_spend(parent, unsigned, "update", owner[1], verify=verify, **wrong)

    def test_wrong_parent_or_signed_candidate_fails_before_signer(self):
        parent, actual = self.transactions["open"], self.transactions["bid_one"]
        unsigned = replace(actual, inputs=tuple(replace(i, script=b"") for i in actual.inputs))
        funding = self.by_txid[unsigned.inputs[2].txid]
        calls = []
        signer = self.funding_signer(key(20)[0], calls)
        with self.assertRaisesRegex(ValueError, "actual parent"):
            self.api.pair_spend(replace(parent, locktime=parent.locktime ^ 1), unsigned, "bid",
                                funding_parent=funding, funding_signer=signer)
        with self.assertRaisesRegex(ValueError, "unsigned"):
            self.api.pair_spend(parent, actual, "bid", funding_parent=funding, funding_signer=signer)
        self.assertEqual(calls, [])

    def test_funding_codeseparator_is_rejected_before_signing(self):
        parent, actual = self.transactions["open"], self.transactions["bid_one"]
        unsigned = replace(actual, inputs=tuple(replace(i, script=b"") for i in actual.inputs))
        funding = self.by_txid[unsigned.inputs[2].txid]
        vout = unsigned.inputs[2].vout
        modified_output = replace(funding.outputs[vout], script=b"\xab" + funding.outputs[vout].script)
        outputs = list(funding.outputs)
        outputs[vout] = modified_output
        altered_funding = replace(funding, outputs=tuple(outputs))
        changed = replace(unsigned, inputs=(*unsigned.inputs[:2], replace(unsigned.inputs[2], txid=altered_funding.txid_wire())))
        calls = []
        with self.assertRaisesRegex(ValueError, "OP_CODESEPARATOR"):
            self.api.pair_spend(parent, changed, "bid", funding_parent=altered_funding,
                                funding_signer=self.funding_signer(key(20)[0], calls))
        self.assertEqual(calls, [])

    def test_contaminated_module_cache_is_rejected_before_importing_dependencies(self):
        for module in ("fourthgraph.bsv.transaction", "namespace_project.lease"):
            with self.subTest(module=module):
                code = ("import sys,types; "
                        "sys.path[:0]=[sys.argv[1],sys.argv[2]]; "
                        "m=types.ModuleType(sys.argv[3]); m.__file__='/tmp/unapproved.py'; "
                        "sys.modules[sys.argv[3]]=m; import namespace_project.contracts")
                result = subprocess.run([sys.executable, "-c", code, str(ROOT / "src"), str(REFERENCE), module],
                                        text=True, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("outside the namespace checkout", result.stderr)


if __name__ == "__main__":
    unittest.main()
