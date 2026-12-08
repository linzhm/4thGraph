"""Compile-only provenance checks for the fixed-gate direct-pay experiment."""

from hashlib import sha256
import json
from pathlib import Path
import unittest

from namespace_project.direct_fixed_source import MAX_QUOTE, SOURCE, compile_source, quote_capacity
from namespace_project.direct_fixed_bid import script, tx

HERE = Path(__file__).resolve().parent
PROFILE = HERE / "fixtures" / "direct-fixed-experiment" / "public-profile.json"


class DirectFixedSourceTest(unittest.TestCase):
    def test_imported_forth_snapshot_has_not_changed(self):
        snapshot = json.loads((SOURCE / "source-snapshot.json").read_bytes())
        expected = snapshot["original"]
        self.assertEqual(set(expected) - set(snapshot["reused"]), {p.name for p in SOURCE.glob("*.fth")})
        for name, digest in expected.items():
            with self.subTest(source=name):
                path = SOURCE / snapshot["reused"].get(name, name)
                self.assertEqual(sha256(path.read_bytes()).hexdigest(), snapshot["adapted"].get(name, digest))

    def test_compile_matches_the_locally_mined_fixture(self):
        profile = json.loads(PROFILE.read_bytes())
        source = compile_source(bytes.fromhex(profile["chain_id"]),
                                [bytes.fromhex(x) for x in profile["prefix_payees"]],
                                price_floor=profile["price_floor"])
        self.assertEqual(len(source.auction_code), 38149)
        self.assertEqual(len(source.lease_code), 1712)
        self.assertEqual(sha256(source.auction_code).hexdigest(), profile["auction_lock_sha256"])
        self.assertEqual(sha256(source.lease_code).hexdigest(), profile["lease_lock_sha256"])
        free = tx.Output(22_000, script.push(b"\x02" + bytes(96)) + b"\xab" + source.auction_code)
        self.assertEqual(tx.hash256(free.serialize()).hex(), profile["free_output_sha256d"])
        self.assertEqual((profile["term_blocks"], profile["grace_blocks"]), (20, 0))

    def test_profile_is_bound_and_increment_capacity_is_exact(self):
        profile = json.loads(PROFILE.read_bytes())
        chain = bytes.fromhex(profile["chain_id"])
        payees = [bytes.fromhex(x) for x in profile["prefix_payees"]]
        source = compile_source(chain, payees)
        changed = payees.copy()
        changed[-1] = bytes.fromhex("01" * 20)
        self.assertNotEqual(source.auction_code, compile_source(chain, changed).auction_code)
        self.assertNotEqual(source.domain, compile_source(bytes(32), payees).domain)
        self.assertEqual(quote_capacity(67_200), 399)
        self.assertEqual(quote_capacity(1), 545)
        self.assertEqual(quote_capacity(MAX_QUOTE), 1)
        for invalid in (0, -1, MAX_QUOTE + 1, True):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                quote_capacity(invalid)


if __name__ == "__main__":
    unittest.main()
