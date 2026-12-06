"""Exercise the fixture runner and real SPV signing-request dispatch offline."""

import json
from pathlib import Path
import unittest

from run_token_foundry import run_check, run_fixture, spv_provider
from shared.token_foundry import ordered_signing_rows


class RunnerTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).with_name("token_foundry_lifecycle.json")
        self.fixture = json.loads(path.read_text(encoding="utf-8"))
        self.split = next(stage for stage in self.fixture["sequence"] if stage["id"] == "split")

    def test_real_spv_split_matches_rc5_and_coloroot_is_missing(self):
        report = run_fixture(self.fixture, {"spv-token": spv_provider, "coloroot": None})
        check, = report["checks"]
        self.assertEqual((check["stage"], check["phase"]), ("split", "prepare"))
        self.assertEqual(check["adapters"]["spv-token"]["status"], "passed")
        self.assertEqual(check["adapters"]["coloroot"], {"status": "adapter_not_provided"})

    def test_runner_reports_unsupported_and_failed_checks(self):
        unsupported = run_check({**self.split, "operation": "seize"}, "prepare", spv_provider)
        self.assertEqual(unsupported["status"], "unsupported_capability")

        def wrong_expected(stage):
            adapter, request, _ = spv_provider(stage)
            return adapter, request, {"signing": {}}

        self.assertEqual(run_check(self.split, "prepare", wrong_expected)["status"], "adapter_failed")

    def test_broken_provider_is_an_infrastructure_error(self):
        def broken(stage):
            raise FileNotFoundError("fixture unavailable")

        self.assertEqual(run_check(self.split, "prepare", broken), {
            "status": "infrastructure_error", "detail": "FileNotFoundError: fixture unavailable",
        })

    def test_shared_formatter_uses_supplied_sighash(self):
        row, = ordered_signing_rows([("holder", b"\x02", b"\x03", b"\xc3")])
        self.assertEqual(row, {"vin": 0, "role": "holder", "key": "02", "digest": "03", "sighash": "c3"})


if __name__ == "__main__":
    unittest.main()
