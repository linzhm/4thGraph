"""Check synthetic CPN starting data without running a receipt replay."""

from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.cli import main
from fourthgraph.replay.cpn_start import load_starting_fixture, observed_start, start_id
from fourthgraph.reporting import transaction_from_record


FIXTURE = Path(__file__).resolve().parents[1] / "projects/proof-counter/fixtures/cpn-fixed-start.json"
START_ID = "eacc14c1a102a14b6f895de9ed8e6b5efa22d3d202f9eb9ae5ebce8d5c94a062"


def receipt_for(fixture):
    bootstrap = Transaction.parse(bytes.fromhex(fixture["parent"]["raw"]))
    output = Output(1_020_000, b"\x51")
    tx = Transaction((Input(bootstrap.txid_wire(), 0),), (output,))
    return {
        "schema_version": 1,
        "evidence_scope": "synthetic",
        "bootstrap": {"raw": bootstrap.serialize().hex(), "height": 3},
        "deployment": {"raw": tx.serialize().hex(), "txid": tx.txid(), "transaction_version": tx.version,
                       "bytes": len(tx.serialize()), "previous": [f"{bootstrap.txid()}:0"],
                       "validation_context": deepcopy(fixture["validation_context"])},
        "build": {
            "deployment_outputs": [{"satoshis": output.value, "script_hex": output.script.hex()}],
            "input": {"value": 19}, "sighash": "41", "target": "both",
            "stages": [{"name": "advance", "authorizer": "operator"}, {"name": "decide", "authorizer": "bob"}],
            "receipt": {"satoshis": 0}, "terminal_outputs": {"review": {"satoshis": 1_000_000},
                                                           "settle": {"satoshis": 1_000_000}},
        },
    }


class CPNStartTests(TestCase):
    def setUp(self):
        self.fixture = load_starting_fixture(FIXTURE)
        self.receipt = receipt_for(self.fixture)

    def command(self, *args, exit_code=None):
        output = StringIO()
        with redirect_stdout(output):
            if exit_code is None:
                main(["cpn", "inspect-start", *args])
            else:
                with self.assertRaises(SystemExit) as exited:
                    main(["cpn", "inspect-start", *args])
                self.assertEqual(exited.exception.code, exit_code)
        return json.loads(output.getvalue())

    def test_versioned_fixture_keeps_the_known_start_identity(self):
        report = self.command(str(FIXTURE))
        self.assertEqual(report["start_id"], START_ID)
        self.assertEqual(report["status"], "inspected")
        self.assertEqual(report["script_replay"], "not_run")

    def test_receipt_projects_from_raw_ordered_inputs_and_matches_fixture(self):
        self.assertEqual(observed_start(self.receipt), self.fixture)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "receipt.json"
            path.write_text(json.dumps(self.receipt))
            report = self.command(str(path), "--receipt", "--starting-fixture", str(FIXTURE))
        self.assertEqual(report["status"], "match")
        self.assertEqual(report["expected_start_id"], START_ID)

    def test_consistent_but_shifted_context_changes_the_start(self):
        self.receipt["bootstrap"]["height"] += 1
        self.receipt["deployment"]["validation_context"]["utxo_heights"] = [4]
        self.receipt["deployment"]["validation_context"]["spend_height"] = 5
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "receipt.json"
            path.write_text(json.dumps(self.receipt))
            report = self.command(str(path), "--receipt", "--starting-fixture", str(FIXTURE), exit_code=1)
        self.assertEqual(report["status"], "mismatch")
        self.assertEqual(report["expected_start_id"], START_ID)
        self.assertNotEqual(report["start_id"], START_ID)

    def test_fixture_rejects_parent_output_metadata_that_does_not_match(self):
        self.fixture["ordered_utxos"][0]["satoshis"] += 1
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad-fixture.json"
            path.write_text(json.dumps(self.fixture))
            with self.assertRaisesRegex(ValueError, "do not match their serialized parent outputs"):
                load_starting_fixture(path)

    def test_receipt_rejects_raw_transaction_metadata_mismatch(self):
        self.receipt["deployment"]["bytes"] += 1
        with self.assertRaisesRegex(ValueError, "metadata does not match the raw transaction"):
            observed_start(self.receipt)

    def test_receipt_rejects_inconsistent_funding_height_and_reported_output(self):
        with self.subTest("height"):
            invalid = deepcopy(self.receipt)
            invalid["bootstrap"]["height"] = 2
            with self.assertRaisesRegex(ValueError, "differ from the recorded funding parent"):
                observed_start(invalid)
        with self.subTest("output"):
            invalid = deepcopy(self.receipt)
            invalid["build"]["deployment_outputs"][0]["script_hex"] = "52"
            with self.assertRaisesRegex(ValueError, "differ from the stated plan outputs"):
                observed_start(invalid)

    def test_existing_node_record_reader_remains_strict(self):
        row = self.receipt["deployment"]
        self.assertEqual(transaction_from_record(row, node_observed=False).txid(), row["txid"])
        with self.assertRaises(KeyError):
            transaction_from_record(row)
        with self.assertRaisesRegex(ValueError, "Node verdicts do not match the input count"):
            transaction_from_record({**row, "bsv_node": {"input_scripts": []}})

    def test_start_id_covers_policy(self):
        self.assertEqual(start_id(self.fixture), START_ID)
        shifted = deepcopy(self.fixture)
        shifted["policy"]["deployment_fee_satoshis"] += 1
        self.assertNotEqual(start_id(shifted), START_ID)

    def test_vin_order_is_preserved_for_multiple_outputs_of_one_parent(self):
        parent = Transaction((Input(b"\x22" * 32, 0),), (Output(800_000, b"\x51"), Output(230_000, b"\x52")))
        self.receipt["bootstrap"]["raw"] = parent.serialize().hex()
        self.receipt["deployment"]["validation_context"]["utxo_heights"] = [3, 3]

        def inspect(vouts):
            tx = Transaction(tuple(Input(parent.txid_wire(), vout) for vout in vouts), (Output(1_020_000, b"\x51"),))
            self.receipt["deployment"].update(raw=tx.serialize().hex(), txid=tx.txid(), bytes=len(tx.serialize()),
                                              previous=[f"{parent.txid()}:{vout}" for vout in vouts])
            return observed_start(self.receipt)

        first, second = inspect((0, 1)), inspect((1, 0))
        self.assertEqual([row["outpoint"] for row in second["ordered_utxos"]],
                         [f"{parent.txid()}:1", f"{parent.txid()}:0"])
        self.assertNotEqual(start_id(first), start_id(second))

    def test_fixture_rejects_ambiguous_json_before_projecting(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "duplicate.json"
            path.write_text('{"schema_version": 1, "schema_version": 1}')
            with self.assertRaisesRegex(ValueError, "duplicate"):
                load_starting_fixture(path)
