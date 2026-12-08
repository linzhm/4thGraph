"""Direct BID transaction construction and actual-input binding tests."""
from dataclasses import replace
import json
import lzma
from pathlib import Path
import unittest

from namespace_project.direct_fixed_bid import prepare_bid, tx, script, payments
from namespace_project.direct_fixed_source import compile_source, RESERVE
from hashlib import sha256

PROFILE = Path(__file__).parent / "fixtures" / "direct-fixed-experiment" / "public-profile.json"


class DirectFixedBidTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        profile = json.loads(PROFILE.read_bytes())
        cls.payees = tuple(bytes.fromhex(x) for x in profile["prefix_payees"])
        cls.policy = compile_source(bytes.fromhex(profile["chain_id"]), cls.payees)
        cls.old_bidder, cls.bidder = b"\x11" * 20, b"\x22" * 20
        cls.zone, cls.round_id = b"\x33" * 32, b"\x44" * 32
        cls.table = cls.old_bidder + (67_200).to_bytes(8, "little")
        descriptor = sha256(cls.table).digest() + (67_200).to_bytes(8, "little")
        fields = cls.round_id + cls.old_bidder + cls.zone + (67_200).to_bytes(8, "little") + (114).to_bytes(4, "little") + descriptor
        cls.previous = tx.Transaction((tx.Input(b"\x55" * 32, 0),), tuple(
            tx.Output(amount, script.push(bytes([role]) + fields) + b"\xab" + cls.policy.auction_code)
            for role, amount in ((0, RESERVE - 1), (1, 1))
        ))
        cls.funding = tx.Transaction((tx.Input(b"\x66" * 32, 0),), (
            tx.Output(80_000, payments.p2pkh_lock(cls.bidder)),))

    def prepare(self, **overrides):
        kwargs = dict(bidder=self.bidder, zone=self.zone, quote=71_400, prefix_payees=self.payees,
                      min_fee_sats=1, max_fee_sats=10_000)
        kwargs.update(overrides)
        return prepare_bid(self.policy, self.previous.serialize(), self.funding.serialize(), 0, self.table, **kwargs)

    def test_actual_inputs_payments_and_fee_are_bound(self):
        result = self.prepare()
        candidate = result.transaction
        self.assertEqual(tuple((i.txid, i.vout) for i in candidate.inputs),
                         ((self.previous.txid_wire(), 0), (self.previous.txid_wire(), 1),
                          (self.funding.txid_wire(), 0)))
        self.assertEqual(tuple(out.value for out in candidate.outputs),
                         (21_999, 1, 67_200, 66, 66, 66, 66, 66, 66, 3_804))
        self.assertEqual(candidate.outputs[2].script, payments.p2pkh_lock(self.old_bidder))
        self.assertEqual(result.fee_sats, 8_600)
        self.assertEqual(len(result.funding_digest), 32)
        self.assertEqual(result.successor_table, self.table + self.bidder + (71_400).to_bytes(8, "little"))
        self.assertEqual(len(result.covenant_script_sigs), 2)

    def test_underbid_and_unapproved_fee_or_payees_fail(self):
        for changes in ({"quote": 71_399}, {"max_fee_sats": 8_599},
                        {"prefix_payees": self.payees[:-1] + (b"\x77" * 20,)}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.prepare(**changes)

    def test_above_minimum_is_valid_and_funds_are_all_accounted(self):
        result = self.prepare(quote=73_000)
        self.assertEqual(result.fee_sats, 7_000)
        self.assertEqual(sum(out.value for out in result.transaction.outputs), 22_000 + 73_000)
        self.assertEqual(result.transaction.outputs[2].value, 67_200)

    def test_reentry_updates_one_row_and_never_extends_funding_approval(self):
        first = self.prepare()
        later = tx.Transaction((tx.Input(b"\x99" * 32, 0),), (
            tx.Output(85_000, payments.p2pkh_lock(self.old_bidder)),))
        second = prepare_bid(self.policy, first.transaction.serialize(), later.serialize(), 0,
                             first.successor_table, bidder=self.old_bidder, zone=b"\x88" * 32,
                             quote=75_863, prefix_payees=self.payees, min_fee_sats=1, max_fee_sats=10_000)
        self.assertEqual(len(second.successor_table), 56)
        self.assertEqual(int.from_bytes(second.successor_table[20:28], "little"), 75_863)
        self.assertEqual(int.from_bytes(second.successor_table[48:56], "little"), 71_400)
        self.assertEqual(tuple(out.value for out in second.transaction.outputs[2:]),
                         (71_400, 70, 70, 70, 70, 70, 70, 1_960, 2_083))
        self.assertEqual(sum(out.value for out in second.transaction.outputs[2:]), 75_863)
        self.assertNotEqual(first.funding_digest, second.funding_digest)
        changed_zone = self.prepare(zone=b"\xaa" * 32)
        self.assertNotEqual(first.funding_digest, changed_zone.funding_digest)
        self.assertNotEqual(first.covenant_script_sigs, changed_zone.covenant_script_sigs)

    def test_funding_transaction_is_part_of_the_approved_candidate(self):
        first = self.prepare()
        other = replace(self.funding, inputs=(tx.Input(b"\x77" * 32, 0),))
        changed = prepare_bid(self.policy, self.previous.serialize(), other.serialize(), 0, self.table,
                              bidder=self.bidder, zone=self.zone, quote=71_400, prefix_payees=self.payees,
                              min_fee_sats=1, max_fee_sats=10_000)
        self.assertNotEqual(first.transaction.inputs[2].outpoint(), changed.transaction.inputs[2].outpoint())
        self.assertNotEqual(first.funding_digest, changed.funding_digest)
        self.assertNotEqual(first.covenant_script_sigs, changed.covenant_script_sigs)

    def test_funding_codeseparator_is_rejected_but_pushed_byte_is_not(self):
        for funding_script, rejected in (
            (b"\xab" + payments.p2pkh_lock(self.bidder), True),
            (payments.p2pkh_lock(b"\xab" + b"\x22" * 19), False),
        ):
            with self.subTest(rejected=rejected):
                funding = replace(self.funding, outputs=(replace(self.funding.outputs[0], script=funding_script),))
                args = (self.policy, self.previous.serialize(), funding.serialize(), 0, self.table)
                kwargs = dict(bidder=self.bidder, zone=self.zone, quote=71_400, prefix_payees=self.payees,
                              min_fee_sats=1, max_fee_sats=10_000)
                if rejected:
                    with self.assertRaisesRegex(ValueError, "OP_CODESEPARATOR"):
                        prepare_bid(*args, **kwargs)
                else:
                    result = prepare_bid(*args, **kwargs)
                    expected = tx.hash256(tx.preimage_forkid(result.transaction, 2, funding.outputs[0].value,
                                                            funding_script, 0x41))
                    self.assertEqual(result.funding_digest, expected)

    def test_previous_transaction_resource_limit(self):
        def pad_to_limit(transaction):
            extra = tx.Output(0, b"\x00" * 100_000)
            with_extra = replace(transaction, outputs=transaction.outputs + (extra,))
            length = 100_000 + 2_000_000 - len(with_extra.serialize())
            padded = replace(with_extra, outputs=transaction.outputs + (replace(extra, script=b"\x00" * length),))
            raw = padded.serialize()
            self.assertEqual(len(raw), 2_000_000)
            return raw

        previous, funding = self.previous.serialize(), self.funding.serialize()
        kwargs = dict(bidder=self.bidder, zone=self.zone, quote=71_400, prefix_payees=self.payees,
                      min_fee_sats=1, max_fee_sats=10_000)
        for which in ("previous", "funding"):
            with self.subTest(which=which):
                bounded = pad_to_limit(self.previous if which == "previous" else self.funding)
                args = [self.policy, bounded if which == "previous" else previous,
                        bounded if which == "funding" else funding, 0, self.table]
                self.assertEqual(len(prepare_bid(*args, **kwargs).funding_digest), 32)
                args[1 if which == "previous" else 2] = bounded + b"\x00"
                with self.assertRaisesRegex(ValueError, "bounded actual"):
                    prepare_bid(*args, **kwargs)

    def test_same_script_alone_is_not_namespace_provenance(self):
        # Construction only binds the supplied bytes; identical scripts created
        # by another funding transaction are not proof of a real namespace.
        fake = replace(self.previous, inputs=(tx.Input(b"\xaa" * 32, 0),))
        result = prepare_bid(self.policy, fake.serialize(), self.funding.serialize(), 0, self.table,
                             bidder=self.bidder, zone=self.zone, quote=71_400, prefix_payees=self.payees,
                             min_fee_sats=1, max_fee_sats=10_000)
        self.assertNotEqual(result.transaction.inputs[0].txid, self.previous.txid_wire())

    def test_predecessor_and_table_are_not_interchangeable(self):
        wrong_table = self.old_bidder + (67_201).to_bytes(8, "little")
        with self.assertRaises(ValueError):
            prepare_bid(self.policy, self.previous.serialize(), self.funding.serialize(), 0, wrong_table,
                        bidder=self.bidder, zone=self.zone, quote=71_400, prefix_payees=self.payees,
                        min_fee_sats=1, max_fee_sats=10_000)
        other = replace(self.previous.outputs[1], value=2)
        bad_parent = replace(self.previous, outputs=(self.previous.outputs[0], other))
        with self.assertRaises(ValueError):
            prepare_bid(self.policy, bad_parent.serialize(), self.funding.serialize(), 0, self.table,
                        bidder=self.bidder, zone=self.zone, quote=71_400, prefix_payees=self.payees,
                        min_fee_sats=1, max_fee_sats=10_000)
        swapped = replace(self.previous, outputs=tuple(reversed(self.previous.outputs)))
        with self.assertRaises(ValueError):
            prepare_bid(self.policy, swapped.serialize(), self.funding.serialize(), 0, self.table,
                        bidder=self.bidder, zone=self.zone, quote=71_400, prefix_payees=self.payees,
                        min_fee_sats=1, max_fee_sats=10_000)

    def test_reconstruct_recorded_actual_bid_without_wallet_secret(self):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec, utils

        fixture = PROFILE.parent / "bid-fixture.json.xz"
        compressed = fixture.read_bytes()
        self.assertEqual(sha256(compressed).hexdigest(),
                         "ea7404ce34dfc383a30e12f528114babd0c3f9978f561c3c68ec712dac79748c")
        decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
        raw = decoder.decompress(compressed, max_length=1_000_000)
        self.assertTrue(decoder.eof)
        self.assertEqual(decoder.unused_data, b"")
        self.assertEqual(sha256(raw).hexdigest(),
                         "97273935bd32efa837aa6715f8b84bdc0c45d320792cb1a070c5c3e81323e636")
        report = json.loads(raw)
        self.assertEqual(report["schema"], "yns.direct-fixed-bid-regtest/1")
        self.assertEqual(report["source_report_sha256"],
                         "4fd5af8e74f7ab599155e6468c82d005635301465bb8dce5a27ccf80304882f3")
        parent = tx.Transaction.parse(bytes.fromhex(report["confirmed"]["open_mo"]["transaction_hex"]))
        funding = tx.Transaction.parse(bytes.fromhex(report["confirmed"]["root"]["transaction_hex"]))
        actual = tx.Transaction.parse(bytes.fromhex(report["confirmed"]["bid_mo"]["transaction_hex"]))
        for name, parsed in (("root", funding), ("open_mo", parent), ("bid_mo", actual)):
            self.assertEqual(parsed.txid(), report["confirmed"][name]["txid"])
        old = parent.outputs[0].script[2:139]
        new = actual.outputs[0].script[2:139]
        table = old[33:53] + old[85:93]
        quote = int.from_bytes(new[85:93], "little")
        funding_vout = actual.inputs[2].vout
        fee = funding.outputs[funding_vout].value - quote
        result = prepare_bid(self.policy, parent.serialize(), funding.serialize(), funding_vout, table,
                             bidder=new[33:53], zone=new[53:85], quote=quote, prefix_payees=self.payees,
                             min_fee_sats=fee, max_fee_sats=fee)
        unsigned = replace(actual, inputs=tuple(replace(item, script=b"") for item in actual.inputs))
        self.assertEqual(result.transaction.serialize(), unsigned.serialize())
        self.assertEqual(result.covenant_script_sigs, tuple(item.script for item in actual.inputs[:2]))
        fully_assembled = result.transaction.with_script(0, result.covenant_script_sigs[0])
        fully_assembled = fully_assembled.with_script(1, result.covenant_script_sigs[1])
        fully_assembled = fully_assembled.with_script(2, actual.inputs[2].script)
        self.assertEqual(fully_assembled.serialize(), actual.serialize())
        funding_lock = funding.outputs[funding_vout].script
        wallet_witness = actual.inputs[2].script
        self.assertEqual((funding_lock[0], funding_lock[-1]), (33, 0xac))
        self.assertEqual(wallet_witness[0], len(wallet_witness) - 1)
        self.assertEqual(wallet_witness[-1], 0x41)
        public_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256K1(), funding_lock[1:34])
        public_key.verify(wallet_witness[1:-1], result.funding_digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
        self.assertEqual(result.fee_sats, fee)


if __name__ == "__main__":
    unittest.main()
