"""CPN commands share the installed dispatcher and the legacy module entry."""
import unittest
from unittest.mock import patch

from fourthgraph.cli import main as cli_main
from fourthgraph.workflow.protocol import main as protocol_main


class CPNDispatchCompatibilityTests(unittest.TestCase):
    def test_plan_and_tune_preserve_arguments_through_both_entry_points(self):
        for entry in (cli_main, protocol_main):
            for action in ("plan", "tune"):
                with self.subTest(entry=entry.__module__, action=action):
                    with patch("fourthgraph.workflow.protocol.legacy_main", return_value=17) as legacy:
                        self.assertEqual(entry(["cpn", action, "example.fth", "--current", "5"]), 17)
                        legacy.assert_called_once_with(["example.fth", "--current", "5"], cpn_action=action)

    def test_contract_and_algebra_share_both_entry_points(self):
        cases = (
            ("contract", ["example.fth", "--entry", "EXAMPLE"],
             "fourthgraph.workflow.contract_plan.main"),
            ("cpn", ["solve-forth-bivariate", "example.fth"],
             "fourthgraph.workflow.bivariate_quadratic.main"),
        )
        for entry in (cli_main, protocol_main):
            for command, args, target in cases:
                with self.subTest(entry=entry.__module__, command=command):
                    with patch(target, return_value=23) as execute:
                        self.assertEqual(entry([command, *args]), 23)
                        execute.assert_called_once_with(args if command == "contract" else args[1:])

    def test_explicit_cpn_action_remains_available_to_existing_python_callers(self):
        with patch("fourthgraph.workflow.protocol.legacy_main", return_value=19) as legacy:
            self.assertEqual(protocol_main(["example.fth"], cpn_action="plan"), 19)
            legacy.assert_called_once_with(["example.fth"], cpn_action="plan")


if __name__ == "__main__":
    unittest.main()
