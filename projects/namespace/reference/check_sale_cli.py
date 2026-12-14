"""Independent CLI calls over a saved v5 SETTLE. Only this test uses public fixture keys."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from namespace_project._fixture import _key
from namespace_project.direct_fixed_source import compile_profile, load_deploy
from offline_buyout import fixture_spend, tx
from offline_sale_cli import read_tx, PROFILE
from offline_five import vm

HERE = Path(__file__).resolve().parent
LEASE = HERE / "fixtures/buyout-v5-lease.hex"
FUNDING = HERE / "fixtures/buyout-v5-funding.hex"


class SaleCLI(unittest.TestCase):
    def invoke(self, *args, error=None):
        run = subprocess.run([sys.executable, str(HERE / "offline_registration.py"), *map(str, args),
                              "--lease", str(LEASE)], capture_output=True, text=True, timeout=30)
        if error:
            self.assertNotEqual(run.returncode, 0)
            self.assertIn(error, run.stderr)
            return
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_independent(self):
        policy = compile_profile(load_deploy(PROFILE))
        lease = read_tx(LEASE)
        expected = json.loads((HERE.parent / "docs/offline-buyout-five-v5.json").read_bytes())["buyout"]
        self.assertEqual([lease.txid(), 0], expected["source"])
        seller, buyer = _key(1), _key(2)
        funds = ["--funding", FUNDING, "--fee-sats", 5000]
        def verify(template, previous, key):
            raw = bytes.fromhex(template["unsigned_tx"])
            self.assertEqual(sha256(raw).hexdigest(), template["candidate_id"])
            candidate = tx.Transaction.parse(raw)
            self.assertFalse(any(i.script for i in candidate.inputs))
            for i, parent, code, field in ((0, previous, policy.lease_code, "digest"),
                                          (1, read_tx(FUNDING), b"\x51", "funding_digest")):
                output = parent.outputs[candidate.inputs[i].vout]
                digest = tx.hash256(tx.preimage_forkid(candidate, i, output.value, code, 0x41))
                self.assertEqual(digest.hex(), template[field])
            return fixture_spend(policy, previous, candidate, key, bytes.fromhex(template["intent_hex"]))

        args = ["list", *funds, "--funding-vout", 0, "--price-sats", 12800, "--public-key"]
        self.invoke(*args, buyer[1].hex(), error="expected holder key")
        listing = self.invoke(*args, seller[1].hex())
        signed = verify(listing, lease, seller)
        self.assertEqual(signed.txid(), expected["listing"])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "listing.hex"
            path.write_text(listing["unsigned_tx"])
            self.invoke("query", "--listing", path, error="expected signed LIST")
            path.write_text(signed.serialize().hex())
            query = self.invoke("query", "--listing", path)
            self.assertEqual(query["listing"], expected["spent_listing"])
            self.assertEqual(query["price_sats"], 12800)
            self.assertEqual(query["currentness"], "unknown")
            args = ["buyout", "--listing", path, *funds, "--funding-vout", 1, "--public-key", buyer[1].hex()]
            purchase = self.invoke(*args)
            cli = [sys.executable, HERE / "offline_registration.py"]
            packet = subprocess.run([*cli, "pack", "--lease", LEASE, "--listing", path],
                                    capture_output=True, check=True, timeout=30).stdout
            received = json.loads(subprocess.run(
                [*cli, "buyout", "--beef-stdin", "--outpoint", signed.txid() + ":0", *map(str, args[3:])],
                input=packet, capture_output=True, check=True, timeout=30).stdout)
            self.assertTrue(received["listing_authorization_verified"])
            self.assertFalse(received["inclusion_verified"])
            self.assertEqual(received["unsigned_tx"], purchase["unsigned_tx"])
            delivered = verify(purchase, signed, buyer)
            self.assertEqual(delivered.txid(), expected["delivery"])
            bad = Path(tmp) / "missing-share.hex"
            unsigned = tx.Transaction.parse(bytes.fromhex(purchase["unsigned_tx"]))
            missing = replace(unsigned, outputs=unsigned.outputs[:1] + unsigned.outputs[2:])
            bad.write_text(missing.serialize().hex())
            self.invoke(*args, "--candidate", bad, error="candidate differs")
            with self.assertRaisesRegex(vm.ScriptError, "EQUALVERIFY"):
                fixture_spend(policy, signed, missing, buyer)
