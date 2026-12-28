"""Offline v1 cases, no chain access."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from namespace_project.direct_fixed_delivery import free_output, tx
from namespace_project.direct_fixed_source import compile_profile, load_deploy, validate_deploy

CASES = Path(__file__).resolve().parents[1] / "contract/direct-fixed"


class Deployment(unittest.TestCase):
    def test_legacy_bytes_and_new_domain(self):
        old = json.loads((CASES / "cases.json").read_bytes())
        legacy = compile_profile(old)
        profile = load_deploy(CASES / "cases.deploy-v1.json")
        fresh = compile_profile(profile)
        changed = compile_profile(dict(profile, occupancy_sats=2001))
        self.assertNotEqual(fresh.domain, changed.domain)
        self.assertNotEqual(free_output(fresh), free_output(changed))
        self.assertEqual(fresh.term_blocks, 52500)
        self.assertEqual(legacy.term_blocks, 20)
        self.assertEqual(sha256(legacy.auction_code).hexdigest(), old["auction_lock_sha256"])
        self.assertEqual(sha256(legacy.lease_code).hexdigest(), old["lease_lock_sha256"])
        self.assertEqual(tx.hash256(free_output(legacy).serialize()).hex(), old["free_output_sha256d"])

    def test_short_isolation(self):
        from offline_auction import phase

        regular = load_deploy(CASES / "cases.deploy-v1.json")
        short = load_deploy(CASES / "cases.deploy-v1.test-only.json")
        self.assertEqual(regular["term_blocks"], 52_500)
        self.assertEqual(short, dict(regular, test_only=True, term_blocks=12))
        for invalid in (dict(regular, term_blocks=12), dict(regular, test_only=True),
                        dict(short, test_only=1), dict(short, test_only=False)):
            with self.assertRaises(ValueError):
                validate_deploy(invalid)
        self.assertNotEqual(compile_profile(short).domain, compile_profile(regular).domain)

        # Timing only. Assume the last eligible BID confirms just before expiry.
        expiry = 114 + short["term_blocks"]
        window = short["bid_blocks"]
        self.assertEqual(phase(122, 125, window), "bid")
        self.assertEqual(phase(122, expiry, window), "settle")
        self.assertEqual(phase(125, expiry + 2, window), "bid")
        self.assertEqual(phase(125, expiry + 3, window), "settle")

    def test_invalid_policy(self):
        profile = load_deploy(CASES / "cases.deploy-v1.json")
        for key, bad in (("deploy_version", 2), ("term_blocks", True), ("term_blocks", 52501),
                         ("bid_blocks", 0), ("grace_blocks", -1), ("occupancy_sats", 0),
                         ("overlay_fee", 1), ("occupancy_weights", "auction"),
                         ("raise_denominator", 8), ("secondary_platform_bps", 1),
                         ("chain_id", "00" * 32), ("prefix_payees", [])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_deploy(dict(profile, **{key: bad}))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cases.json"
            path.write_text('{"bid_blocks":4,' + json.dumps(profile)[1:])
            with self.assertRaisesRegex(ValueError, "duplicate"):
                load_deploy(path)

    def test_first_offer(self):
        from offline_auction import offer_effect

        profile = load_deploy(CASES / "cases.deploy-v1.json")
        args = dict(term=profile["term_blocks"], fee=profile["occupancy_sats"],
                    valid=True, funded=2000, old_expiry=126, height=125)
        for event in ("public_first", "holder_first"):
            self.assertEqual(offer_effect(event, **dict(args, valid=False)), (0, 0))
            with self.assertRaises(ValueError):
                offer_effect(event, **dict(args, funded=1999))
            for step in ("listing", event, "raise", "raise", "settle"):
                self.assertEqual(offer_effect(step, **args), (52500, 2000) if step == event else (0, 0))
        for h in (126, 127):
            with self.assertRaises(ValueError):
                offer_effect("holder_first", **dict(args, height=h))
