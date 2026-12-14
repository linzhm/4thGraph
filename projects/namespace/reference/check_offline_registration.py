"""Run the isolated registration CLI as a user and check its output."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from tempfile import TemporaryDirectory


class RegistrationCLI(unittest.TestCase):
    def invoke(self, name, after, *args):
        return subprocess.run([sys.executable, str(Path(__file__).with_name("offline_registration.py")),
                               name, "192.0.2.10", after, *args], capture_output=True, text=True, timeout=240)

    def test_roundtrip(self):
        result = self.invoke("mo.yes", "192.0.2.11")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["before"], report["after"]), ("192.0.2.10", "192.0.2.11"))
        self.assertNotEqual(report["initial_zone"], report["updated_zone"])
        for key in ("duplicate_rejected", "wrong_key_rejected", "stale_rejected"):
            self.assertIs(report[key], True)
        self.assertFalse(report["chain_verified"] or report["holder_authorized"])

    def test_mixed_one_bid(self):
        base = Path(__file__).resolve().parents[1]
        config = base / "contract/direct-fixed/cases.mixed-five-v6.json"
        run = self.invoke("money.yes", "192.0.2.11", "--deploy", str(config),
                          "--sale-start", "6400", "--sale-buyout", "12800")
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual(report, json.loads((base / "docs/offline-mixed-five-v6.json").read_bytes()))
        sale = report["buyout"]
        self.assertEqual(sale["source"], [report["issuance"]["settlement"], 0])
        self.assertEqual(sale["spent_high"], [sale["first_bid"], 0])
        self.assertEqual(sale["seller_at_bid"] + sum(sale["shares_at_bid"]), 6400)
        self.assertEqual(sale["compensation"] + sale["reward"] + sum(sale["topups"]), 12800)
        self.assertEqual([a + b for a, b in zip(sale["shares_at_bid"], sale["topups"])], [200]*5)
        self.assertEqual((sale["occupancy_at_bid"], sale["occupancy_at_buyout"]), (2000, 0))
        self.assertEqual(sale["credits_after"] - sale["credits_before"], 52500)
        for flag in ("initial_short_rejected", "direct_conflict", "settle_conflict", "missing_topup_rejected",
                     "duplicate_compensation_rejected", "stale_distribution_rejected", "buyer_update_verified"):
            self.assertTrue(sale[flag])
        self.assertFalse(sale["cutoff_enforced"] or report["chain_verified"])

    def test_buyout_only(self):
        base = Path(__file__).resolve().parents[1]
        path = base / "contract/direct-fixed/cases.buyout-five-v5.json"
        for price in (12800, 12801):
            run = self.invoke("money.yes", "192.0.2.11", "--deploy", str(path), "--sale-buyout", str(price))
            self.assertEqual(run.returncode, 0, run.stderr)
            report = json.loads(run.stdout)
            if price == 12800:
                self.assertEqual(report, json.loads((base / "docs/offline-buyout-five-v5.json").read_bytes()))
            self.assertNotIn("listing_preview", report)
            sale = report["buyout"]
            self.assertEqual(sale["source"], [report["issuance"]["settlement"], 0])
            self.assertEqual(sale["spent_listing"], [sale["listing"], 0])
            self.assertEqual(sale["seller"], report["issuance"]["winner"])
            self.assertNotEqual(sale["seller"], sale["buyer"])
            self.assertEqual(sale["shares_sats"], [price - 12600, 200, 200, 200, 200])
            self.assertEqual(sale["seller_sats"], 11800)
            self.assertEqual(sale["occupancy_sats"], [400]*5)
            self.assertEqual(sale["credits_after"] - sale["credits_before"], 52500)
            self.assertTrue(sale["buyer_update_verified"] and sale["seller_update_rejected"])
            self.assertEqual(sale["buyer_resolved"], report["after"])
            self.assertEqual(set(sale["rejected"]), {"wrong_seller", "wrong_signature", "changed_price",
                             "changed_buyer", "changed_origin", "no_extension", "missing_share",
                             "missing_occupancy", "missing_seller", "underpaid_seller", "duplicate_lease"})

    def test_listing_modes(self):
        path = Path(__file__).resolve().parents[1] / "contract/direct-fixed/cases.auction-five-v4.json"
        digests = set()
        for mode, start, buyout in (("auction", 6400, None), ("buyout", None, 12800), ("both", 6400, 12800)):
            flags = []
            if start:
                flags.extend(["--sale-start", str(start)])
            if buyout:
                flags.extend(["--sale-buyout", str(buyout)])
            run = self.invoke("money.yes", "192.0.2.11", "--deploy", str(path), *flags)
            self.assertEqual(run.returncode, 0, run.stderr)
            report = json.loads(run.stdout)
            preview = report["listing_preview"]
            terms = preview["terms"]
            self.assertEqual(terms["lease"], [report["issuance"]["update"], 0])
            self.assertEqual((terms["mode"], terms["start_sats"], terms["buyout_sats"]), (mode, start, buyout))
            self.assertFalse(preview["executable"] or preview["owner_authorized"] or preview["payments_applied"])
            digests.add(preview["preview_sha256"])
        self.assertEqual(len(digests), 3)

    def test_variable_open(self):
        base = Path(__file__).resolve().parents[1]
        path = base / "contract/direct-fixed/cases.auction-five-v4.json"
        reports = []
        for first, second in ((1, 2), (67201, 71402)):
            run = self.invoke("money.yes", "192.0.2.11", "--deploy", str(path), "--opening-sats", str(first))
            self.assertEqual(run.returncode, 0, run.stderr)
            report = json.loads(run.stdout)
            reports.append(report)
            item = report["issuance"]
            self.assertEqual((item["open_sats"], item["bid_sats"], item["compensation_sats"]),
                             (first, second, first))
            self.assertEqual((item["credits"], item["covenant_inputs_verified"]), (52500, 5))
            self.assertTrue(item["direct_claim_rejected"] and report["stale_rejected"])
            self.assertEqual(item["assumed_heights"], [107, 110, 114])
            self.assertFalse(item["cutoff_enforced"])
        self.assertEqual(reports[0]["root"], reports[1]["root"])
        self.assertEqual(reports[1], json.loads((base / "docs/offline-auction-five-v4.json").read_bytes()))
        for version, amount, error in ((4, 0, "positive opening quote"), (3, 67201, "requires v4")):
            config = path.with_name(f"cases.auction-five-v{version}.json")
            run = self.invoke("money.yes", "192.0.2.11", "--deploy", str(config), "--opening-sats", str(amount))
            self.assertNotEqual(run.returncode, 0)
            self.assertIn(error, run.stderr)

    def test_auction_five(self):
        base = Path(__file__).resolve().parents[1]
        path = base / "contract/direct-fixed/cases.auction-five-v3.json"
        run = self.invoke("money.yes", "192.0.2.11", "--deploy", str(path))
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual(report, json.loads((base / "docs/offline-auction-five-v3.json").read_bytes()))
        self.assertNotIn("free_claim", report)
        self.assertNotIn("free_model", report)
        item = report["issuance"]
        self.assertEqual((item["reserve_sats"], item["first_term_occupancy_sats"]), (0, 0))
        self.assertEqual((item["open_sats"], item["bid_sats"], item["compensation_sats"]), (1, 2, 1))
        self.assertEqual((item["credits"], item["renewal_credits"], item["renewal_sats"]), (52500, 105000, 2000))
        self.assertEqual(item["covenant_inputs_verified"], 5)
        self.assertTrue(item["direct_claim_rejected"] and report["stale_rejected"])
        self.assertFalse(item["cutoff_enforced"] or report["chain_verified"])
        short = self.invoke("mo.yes", "192.0.2.11", "--deploy", str(path))
        self.assertNotEqual(short.returncode, 0)
        self.assertIn("five-character demo required", short.stderr)

    def test_free_five(self):
        base = Path(__file__).resolve().parents[1]
        path = base / "contract/direct-fixed/cases.free-five-v2.json"
        run = self.invoke("money.yes", "192.0.2.11", "--deploy", str(path))
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual(report, json.loads((base / "docs/offline-five-v2.json").read_bytes()))
        claim = report["free_claim"]
        self.assertEqual((claim["short_free_outputs"], claim["registration_sats"], claim["occupancy_sats"]),
                         (0, 0, 0))
        self.assertEqual((claim["wasm_status"], claim["credits"]), ("Prepared", 52500))
        self.assertTrue(claim["script_verified"] and claim["paid_open_script_verified"])
        self.assertTrue(claim["conflict_both_orders"] and claim["non_free_rejected"])
        self.assertFalse(report["chain_verified"] or claim["funding_signed"])

    def test_money(self):
        path = Path(__file__).resolve().parents[1] / "contract/direct-fixed/cases.deploy-v1.json"
        run = self.invoke("money.yes", "192.0.2.11", "--deploy", str(path))
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(run.stdout)
        model, paid = report["free_model"], report["issuance"]
        self.assertEqual((model["registration_sats"], model["occupancy_sats"]), (0, 0))
        self.assertEqual((model["credits"], model["renewal_credits"], model["renewal_sats"]),
                         (52500, 105000, 2000))
        self.assertEqual(model["wasm_status"], "InvalidSuccessor")
        self.assertFalse(model["executable"] or report["chain_verified"] or report["holder_authorized"])
        self.assertTrue(model["conflict_both_orders"] and report["stale_rejected"] and report["wrong_key_rejected"])
        self.assertEqual((paid["open_sats"], paid["bid_sats"]), (67200, 71400))
        self.assertEqual((model["paid_resolved"], paid["resolved_after"]), ("192.0.2.10", "192.0.2.11"))
        self.assertNotEqual(model["update"], paid["update"])

    def test_auction(self):
        run = self.invoke("mo.yes", "192.0.2.11", "--listing-floor", "80000")
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(run.stdout)
        entries = report["lease_entries"]
        self.assertEqual(report["issuance"]["bid_sats"], 71400)
        self.assertEqual(report["issuance"]["compensation_sats"], 67200)
        self.assertFalse(report["issuance"]["cutoff_enforced"])
        self.assertTrue(entries["invalid_entries_rejected"])
        self.assertEqual(entries["ordinary_renewal_zone"], report["updated_zone"])
        self.assertEqual(entries["public"]["lease"], entries["holder"]["lease"])
        self.assertTrue(entries["public"]["renewal_allowed_until_open"])
        self.assertEqual(entries["holder"]["blocks_at_first_offer"], 52500)
        self.assertEqual(entries["holder"]["blocks_at_settle"], 0)
        for mode, price, raised in (("public", 67200, 71400), ("holder", 80000, 85000)):
            item = entries[mode]
            self.assertFalse(item["authorized"] or item["executable"])
            result = item["conditional"]
            self.assertEqual(result["previous_buyer_compensation"], price)
            self.assertEqual(result["raise_to"], raised)
            self.assertEqual(result["resolved"], "192.0.2.10")
            self.assertFalse(result["seller_payment_modeled"])

    def test_short_deploy(self):
        path = Path(__file__).resolve().parents[1] / "contract/direct-fixed/cases.deploy-v1.test-only.json"
        run = self.invoke("mo.yes", "192.0.2.11", "--listing-floor", "80000", "--deploy", str(path))
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(run.stdout)
        deploy, entries = report["deployment"], report["lease_entries"]
        self.assertTrue(deploy["test_only"])
        self.assertEqual(report["issuance"]["assumed_heights"], [107, 110, 114])
        self.assertEqual((deploy["lease_credits"], deploy["assumed_expiry"]), (12, 126))
        self.assertEqual((entries["renewal_fixture_credits"], entries["renewed_credits"],
                          entries["assumed_renewed_expiry"]), (12, 24, 138))
        self.assertEqual(entries["holder"]["blocks_at_first_offer"], 12)
        self.assertEqual(entries["holder"]["blocks_at_settle"], 0)

    def test_deploy(self):
        path = Path(__file__).resolve().parents[1] / "contract/direct-fixed/cases.deploy-v1.json"
        def simulate(cases):
            run = self.invoke("mo.yes", "192.0.2.11", "--listing-floor", "80000", "--deploy", str(cases))
            self.assertEqual(run.returncode, 0, run.stderr)
            return json.loads(run.stdout)

        first = simulate(path)
        self.assertEqual(first["issuance"]["assumed_heights"], [107, 110, 114])
        self.assertEqual(first["deployment"]["lease_credits"], 52500)
        self.assertEqual(first["deployment"]["assumed_grace_end"], 56934)
        self.assertEqual(first["deployment"]["assumed_expiry"], 52614)
        entries = first["lease_entries"]
        self.assertEqual(entries["required_expiry"], dict(direct_transfer=105114, listing=52614, first_before_expiry=105114,
                         sold=105114, no_offer=52614, first_after_expiry=None, atomic_transfer_renewal_available=False))
        self.assertEqual(entries["renewal_fixture_credits"], 52500)
        self.assertEqual(entries["renewed_credits"], 105000)
        self.assertEqual(entries["assumed_renewed_expiry"], 105114)
        self.assertEqual(first["deployment"]["occupancy_preview"], {"root": 1000, "m": 1000, "unassigned": 0})
        with TemporaryDirectory() as tmp:
            other = Path(tmp) / "cases.json"
            other.write_text(json.dumps(dict(json.loads(path.read_bytes()),
                                             grace_blocks=144, bid_blocks=5, price_floor=70001,
                                             occupancy_sats=2001)))
            second = simulate(other)
        self.assertNotEqual(first["root"], second["root"])
        self.assertEqual(second["issuance"]["assumed_heights"], [107, 112, 118])
        self.assertEqual(second["issuance"]["bid_sats"], 74377)
        self.assertEqual(second["deployment"]["lease_credits"], 52500)
        self.assertEqual(second["deployment"]["assumed_grace_end"], 52762)
        self.assertEqual(second["deployment"]["occupancy_preview"], {"root": 1001, "m": 1000, "unassigned": 0})
        for report in (first, second):
            self.assertEqual(report["lease_entries"]["public"]["assumed_open"],
                             report["deployment"]["assumed_grace_end"])

    def test_scope_and_noop(self):
        for name, error in (("other.yes", "invalid choice"), ("mo.yes", "changed A record")):
            result = self.invoke(name, "192.0.2.10")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)


if __name__ == "__main__":
    unittest.main()
