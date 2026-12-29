"""Check that the original approved CR03 case is recoverable from Git."""

from hashlib import sha256
import unittest
from unittest.mock import patch

from projects.coloroot.acceptance import foundry_v1_templates as templates


class FoundryArchivedCaseTests(unittest.TestCase):
    def test_recovers_the_original_issuance_case(self):
        parent, cases = templates.approved_archived_case()
        output = parent.outputs[0]
        self.assertEqual(f"{parent.txid()}:0", templates.OUTPOINT)
        self.assertEqual(len(parent.serialize()), 10_973)
        self.assertEqual(output.value, 10_000)
        self.assertEqual(sha256(output.serialize()).hexdigest(), templates.OUTPUT_SHA256)
        request, built = cases[templates.BUILD]
        recognize_input, recognized = cases[templates.RECOGNIZE]
        self.assertEqual(built, {"status": "Built", "script_pubkey": output.script.hex()})
        self.assertEqual(recognize_input, {"parent": parent, "vout": 0})
        self.assertEqual(recognized, {"status": "Match", "parameters": request["params"]["holder"]})

    def test_archived_case_still_requires_its_independent_digest(self):
        transaction = templates.archived_transaction(templates.OUTPOINT)
        with patch.object(templates, "archived_transaction", return_value=transaction + b"\0"):
            with self.assertRaisesRegex(ValueError, "independently approved digest"):
                templates.approved_archived_case()
