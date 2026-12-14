"""Exercise the Foundry wire boundary against archived Charter parents."""

import json
import lzma
import unittest
import os

from burn_receipt import BurnReceipt
from foundry_archive_preview import ROOT, Transaction, call, preview, ref, run, unsigned


class Preview(unittest.TestCase):
    def test_independent_candidates(self):
        result = run()
        self.assertEqual(result["issue"]["candidate_sha256"],
                         "60ee505cf6bdb945302dd1d12425b061b4a47aa62bb7418fd262d550a94f6531")
        self.assertEqual(result["burn"]["candidate_sha256"],
                         "6dbb35cfaa52130b60bcfed1d3160ca41b1b7113f20e686f5ae18329d3c6d998")
        self.assertEqual([o["units"] for o in result["issue"]["outputs"]], ["100"])
        self.assertEqual([o["units"] for o in result["burn"]["outputs"]], ["310", "75"])

        chain = result["continuation"]
        parent = "ed353904bf431b5ad55ad1d862d1ce7c3af1e49a322ca063549bfb81ff0366fd"
        self.assertEqual([m["output"]["outpoint"] for m in chain["archived_change"]],
                         [parent + ":0", parent + ":1"])
        self.assertEqual(chain["next_candidate_sha256"],
                         "237d3d31b5a30985627f30e83614070884db869f7ca2bdb4cdf849cf4aedc2c1")

    def test_receipt_requires_exact_bytes(self):
        host, _, _, history, _ = preview(verify=True)
        tx = history["partial-burn"]
        evidence = dict(archive="partial-burn", transaction=tx.serialize().hex(), candidate=unsigned(tx))
        for field in ("transaction", "candidate"):
            with self.assertRaisesRegex(ValueError, "different signed archive or candidate"):
                call(host, "validate", operation="receive", output=ref(tx, 0),
                     evidence={**evidence, field: "00"})
        with self.assertRaisesRegex(ValueError, "wrong archived output"):
            call(host, "validate", operation="verify", output=ref(tx, 2), evidence=evidence)

    @unittest.skipUnless(os.getenv("CHARTER_ARCHIVE_REPLAY") == "1", "requires pinned chain-gang")
    def test_signed_application_receipts(self):
        report = run(verify=True)
        effects = report["continuation"]["verified_effects"]
        self.assertEqual(effects["partial-burn"]["burned_units"], "300")
        self.assertEqual(effects["full-burn"]["burned_units"], "125")
        change = effects["partial-burn"]["receipts"]
        self.assertEqual([r["outpoint"] for r in change], effects["full-burn"]["consumed_outpoints"])
        rows = report["mint_receipts"] + change
        self.assertEqual([r["units"] for r in rows], ["300", "50", "75"])
        for row in rows:
            self.assertEqual(row["provenance"], "script-replay")
            self.assertIsNone(row["inclusion"])
            self.assertIsNone(row["spend"])

    def test_archived_burn(self):
        host, refs, states, history, _ = preview()
        self.assertEqual([s.units for s in states], [350, 75])
        packet = json.loads(lzma.decompress((ROOT / "packets.json.xz").read_bytes()))
        raw = packet["actions"]["partial-burn"]["payment"]["raw"]
        archived = Transaction.parse(bytes.fromhex(raw))
        for amount in (40, 300):
            plan = call(host, "prepare", operation="burn", intent=dict(inputs=refs, units=str(amount)))
            draft = Transaction.parse(bytes.fromhex(plan["candidate"]))
            self.assertEqual([i.outpoint() for i in draft.inputs], [i.outpoint() for i in archived.inputs])
            self.assertEqual(BurnReceipt.parse(draft.outputs[2]).quantity, amount)
            self.assertEqual(plan["original"]["signing"]["unsigned_transaction"], plan["candidate"])
            self.assertTrue(plan["original"]["proving"]["statement"])
            if amount == 300:
                self.assertEqual(draft.outputs, archived.outputs)
        swapped = [ref(history["partial-burn"], i) for i in (1, 0)]
        with self.assertRaisesRegex(ValueError, "exact archived inputs"):
            call(host, "prepare", operation="burn", intent=dict(inputs=swapped, units="125"))
        match = call(host, "recognize", transaction=raw, vout=0)["original"]
        self.assertEqual(match["output"], ref(archived, 0))
        self.assertEqual(match["units"], "50")
        with self.assertRaisesRegex(ValueError, "exact archived inputs"):
            call(host, "prepare", operation="burn", intent=dict(inputs=refs[:1], units="40"))


if __name__ == "__main__":
    unittest.main()
