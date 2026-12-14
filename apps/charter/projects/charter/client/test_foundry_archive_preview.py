"""Exercise the Foundry wire boundary against archived Charter parents."""

import json
import lzma
import unittest

from burn_receipt import BurnReceipt
from foundry_archive_preview import ROOT, Transaction, call, preview, ref, run


class Preview(unittest.TestCase):
    def test_independent_candidates(self):
        result = run()
        self.assertEqual(result["issue"]["candidate_sha256"],
                         "60ee505cf6bdb945302dd1d12425b061b4a47aa62bb7418fd262d550a94f6531")
        self.assertEqual(result["burn"]["candidate_sha256"],
                         "6dbb35cfaa52130b60bcfed1d3160ca41b1b7113f20e686f5ae18329d3c6d998")
        self.assertEqual([o["units"] for o in result["issue"]["outputs"]], ["100"])
        self.assertEqual([o["units"] for o in result["burn"]["outputs"]], ["310", "75"])

    def test_archived_burn(self):
        host, refs, states = preview()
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
        match = call(host, "recognize", transaction=raw, vout=0)["original"]
        self.assertEqual(match["output"], ref(archived, 0))
        self.assertEqual(match["units"], "50")
        with self.assertRaisesRegex(ValueError, "exact archived inputs"):
            call(host, "prepare", operation="burn", intent=dict(inputs=refs[:1], units="40"))


if __name__ == "__main__":
    unittest.main()
