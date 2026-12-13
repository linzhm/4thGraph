"""Verify the synthesized relation and its exact-output ingestion rules."""

from dataclasses import replace
import unittest

from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction
from reference import Profile, ReferenceHistory, colored_output, extract_output, transaction_fields
from replay_reference import SPONSOR_LOCK, fixture, replay


class SingleCarrierReferenceTests(unittest.TestCase):
    def setUp(self):
        self.profile, self.anchor, self.sponsors = fixture()
        self.funding = (self.anchor.serialize(), self.sponsors.serialize())
        self.history = ReferenceHistory(self.profile, self.funding)

    def issue(self):
        candidate = Transaction((Input(self.anchor.txid_wire(), 0), Input(self.sponsors.txid_wire(), 0)),
                                (colored_output(self.profile, 100, b"i" * 20),))
        final, transition = self.history.prepare(candidate)
        self.history.accept(final.serialize(), transition.batches)
        return candidate, final

    def test_full_replay_including_independent_split_descendants(self):
        _, final, report = replay()
        self.assertEqual(tuple(report), ("approved_issuance", "one_to_one", "one_to_two",
                                        "left_successor", "right_successor", "two_to_one",
                                        "seven_input_seven_output"))
        self.assertTrue(all(row["reference_frames"] == 1 for row in report.values()))
        split = final["one_to_two"]
        self.assertEqual(final["left_successor"].inputs[0].outpoint(), Input(split.txid_wire(), 0).outpoint())
        self.assertEqual(final["right_successor"].inputs[0].outpoint(), Input(split.txid_wire(), 2).outpoint())
        merge = final["two_to_one"]
        self.assertEqual(tuple(txin.txid for txin in merge.inputs[1:]),
                         (final["left_successor"].txid_wire(), final["right_successor"].txid_wire()))
        self.assertEqual((report["two_to_one"]["carrier"], report["two_to_one"]["ordinary_funding_inputs"]), (1, 1))
        self.assertEqual(report["seven_input_seven_output"]["batches"], (6, 1))
        self.assertEqual(report["seven_input_seven_output"]["output_indexes"], tuple(range(7)))

    def test_two_receivers_extract_the_same_frame_for_different_exact_outputs(self):
        profile, transactions, _ = replay()
        split = transactions["one_to_two"]
        standalone = split.serialize()
        first = extract_output(standalone, Outpoint(split.txid_wire(), 0), profile)
        second = extract_output(standalone, Outpoint(split.txid_wire(), 2), profile)
        self.assertEqual((first["units"], second["units"]), (60, 40))
        self.assertEqual((first["holder"], second["holder"]), ("6c" * 20, "72" * 20))
        self.assertEqual(first["shared_frame_sha256d"], second["shared_frame_sha256d"])
        self.assertNotEqual(first["output"], second["output"])
        self.assertEqual((first["proof_status"], second["proof_status"]), ("not_run", "not_run"))
        with self.assertRaisesRegex(ValueError, "not colored"):
            extract_output(standalone, Outpoint(split.txid_wire(), 1), profile)
        with self.assertRaisesRegex(ValueError, "requested outpoint"):
            extract_output(standalone, Outpoint(bytes(32), 0), profile)

    def test_native_global_binding_excludes_the_final_txid(self):
        candidate, final = self.issue()
        self.assertEqual(transaction_fields(candidate), transaction_fields(final))
        self.assertNotEqual(candidate.txid_wire(), final.txid_wire())
        new = replace(final, outputs=(Output(100, colored_output(self.profile, 100, b"j" * 20).script),))
        with self.assertRaisesRegex(ValueError, "original transaction fields"):
            extract_output(new.serialize(), Outpoint(new.txid_wire(), 0), self.profile)

    def test_sponsor_satoshis_do_not_increase_the_colored_supply(self):
        _, issued = self.issue()
        candidate = Transaction((Input(issued.txid_wire(), 0), Input(self.sponsors.txid_wire(), 1)),
                                (colored_output(self.profile, 105, b"o" * 20),))
        with self.assertRaisesRegex(ValueError, "colored supply must balance"):
            self.history.prepare(candidate)

    def test_only_the_approved_anchor_can_issue(self):
        other = Profile(Input(self.sponsors.txid_wire(), 11).outpoint(), 100)
        history = ReferenceHistory(other, self.funding)
        candidate = Transaction((Input(self.anchor.txid_wire(), 0),), (colored_output(other, 100, b"i" * 20),))
        with self.assertRaisesRegex(ValueError, "neither the approved anchor"):
            history.prepare(candidate)

    def test_a_raw_colored_parent_does_not_replace_its_accepted_statement(self):
        _, issued = self.issue()
        history = ReferenceHistory(self.profile, self.funding + (issued.serialize(),))
        candidate = Transaction((Input(issued.txid_wire(), 0),), (colored_output(self.profile, 100, b"o" * 20),))
        with self.assertRaisesRegex(ValueError, "accepted parent statement"):
            history.prepare(candidate)

    def test_supplemental_batch_must_cover_the_seventh_actual_input(self):
        _, issued = self.issue()
        inputs = (Input(issued.txid_wire(), 0), *(Input(self.sponsors.txid_wire(), i) for i in range(1, 7)))
        unsigned = Transaction(inputs, (colored_output(self.profile, 100, b"m" * 20),))
        final, transition = self.history.prepare(unsigned)
        self.assertEqual(transition.batches, ((0, 1, 2, 3, 4, 5), (6,)))
        with self.assertRaisesRegex(ValueError, "cover every actual input"):
            self.history.accept(final.serialize(), transition.batches[:1])
        self.assertEqual(self.history.accept(final.serialize(), transition.batches), transition)


if __name__ == "__main__":
    unittest.main()
