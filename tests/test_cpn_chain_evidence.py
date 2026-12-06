"""Exercise the chain-evidence transport and its separate offline decisions."""

from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

from fourthgraph.bsv.transaction import Transaction, hash256
from fourthgraph.cli import main
from fourthgraph.workflow.chain_evidence_cli import check


FIXTURE = Path(__file__).resolve().parents[1] / "projects/workflow-examples/fixtures/chain-evidence"


class ChainEvidenceCLITests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.path = Path(scratch.name)
        self.docs = {name: json.loads((FIXTURE / f"{name}.json").read_bytes())
                     for name in ("policy", "snapshot", "proof", "observations")}
        self.outpoint = next(iter(self.docs["observations"]["outpoints"]))
        self.tx_file = FIXTURE / "payment.hex"

    def write(self, name):
        path = self.path / f"{name}.json"
        path.write_text(json.dumps(self.docs[name], sort_keys=True), encoding="utf-8")
        return path

    def report(self, *, point=None, observations=True, transaction=None):
        snapshot = self.write("snapshot")
        self.docs["policy"]["snapshot_sha256"] = sha256(snapshot.read_bytes()).hexdigest()
        return check(self.write("policy"), snapshot, self.write("proof"), point or self.outpoint,
                     observations_path=self.write("observations") if observations else None,
                     transaction_path=transaction)

    def cli(self, point):
        options = [option for name in self.docs for option in (f"--{name}", str(FIXTURE / f"{name}.json"))]
        stdout = StringIO()
        with redirect_stdout(stdout):
            status = main(["cpn", "verify-chain-evidence", *options, "--outpoint", point,
                           "--transaction", str(self.tx_file)])
        return status, json.loads(stdout.getvalue())

    def test_public_entry_point_checks_pinned_branch_and_matching_raw_output(self):
        status, report = self.cli(self.outpoint)
        self.assertEqual(status, 0)
        self.assertEqual(report["headers"]["status"], "matched_reviewer_tip")
        self.assertEqual(report["inclusion"]["status"], "included")
        self.assertEqual(report["confirmations"], {"status": "threshold_met", "required": 2, "count": 2})
        self.assertEqual(report["outpoint_existence"]["status"], "exists")
        self.assertEqual(report["spend"]["status"], "unspent")
        self.assertEqual(report["spend"]["tip"], report["headers"]["tip"])
        self.assertEqual(report["spend"]["sha256"], sha256((FIXTURE / "observations.json").read_bytes()).hexdigest())

    def test_inclusion_never_establishes_a_vout_and_absence_defeats_a_conflicting_observation(self):
        nonexistent = self.outpoint.rsplit(":", 1)[0] + ":2"
        self.docs["observations"]["outpoints"][nonexistent] = "unspent"
        without_raw = self.report(point=nonexistent)
        self.assertEqual(without_raw["inclusion"]["status"], "included")
        self.assertEqual(without_raw["outpoint_existence"]["status"], "unknown")
        self.assertEqual(without_raw["spend"]["scope"], "at_adopted_tip")
        with_raw = self.report(point=nonexistent, transaction=self.tx_file)
        self.assertEqual(with_raw["inclusion"]["status"], "included")
        self.assertEqual(with_raw["outpoint_existence"]["status"], "absent")
        self.assertEqual((with_raw["spend"]["status"], with_raw["spend"]["scope"]), ("unknown", "output_absent"))
        self.assertEqual(self.cli(nonexistent)[0], 1)

    def test_wrong_raw_transaction_does_not_affect_the_merkle_decision(self):
        transaction = Transaction.parse(bytes.fromhex(self.tx_file.read_text()))
        other = Transaction(transaction.inputs, transaction.outputs, locktime=1)
        path = self.path / "other.hex"
        path.write_text(other.serialize().hex())
        report = self.report(transaction=path)
        self.assertEqual(report["inclusion"]["status"], "included")
        self.assertEqual(report["outpoint_existence"]["reason"], "transaction_id_mismatch")

    def test_leaf_padding_and_threshold_are_checked_by_shared_replay(self):
        self.docs["policy"]["min_confirmations"] = 3
        report = self.report()
        self.assertEqual(report["confirmations"], {"status": "insufficient", "required": 3, "count": 2})
        self.docs["proof"]["siblings"].pop(0)
        compact = self.report()
        self.assertEqual(compact["inclusion"]["status"], "invalid_merkle_proof")
        self.assertEqual(compact["spend"]["scope"], "at_adopted_tip")

    def test_changed_snapshot_needs_a_new_reviewer_pin(self):
        snapshot = self.write("snapshot")
        self.assertNotEqual(sha256(snapshot.read_bytes()).hexdigest(), self.docs["policy"]["snapshot_sha256"])
        report = check(FIXTURE / "policy.json", snapshot, FIXTURE / "proof.json", self.outpoint,
                       observations_path=FIXTURE / "observations.json")
        self.assertEqual(report["headers"]["reason"], "snapshot_digest_mismatch")
        self.assertEqual(report["inclusion"]["status"], "unknown")
        self.assertEqual(report["spend"]["scope"], "tip_unavailable")

    def test_independent_observation_must_match_network_and_source(self):
        self.docs["observations"]["source"] = "different-reviewer"
        self.assertEqual(self.report()["spend"]["scope"], "source_not_accepted")
        self.docs["observations"]["source"] = self.docs["policy"]["observation_source"]
        self.docs["observations"]["network"] = "different-network"
        self.assertEqual(self.report()["spend"]["scope"], "wrong_network")
        self.assertEqual(self.report(observations=False)["spend"]["scope"], "missing")

    def test_synthetic_fork_and_later_spend_are_scoped_to_the_selected_tip(self):
        rows = self.docs["snapshot"]["headers"]
        tip = bytes.fromhex(rows[-1]["header"])
        later = tip[:4] + hash256(tip) + hash256(b"offline later observation") + tip[68:]
        rows.append({"header": later.hex(), "tx_count": 1})
        stale = self.report()
        self.assertEqual(stale["confirmations"]["count"], 3)
        self.assertEqual(stale["spend"]["scope"], "different_tip")
        self.docs["observations"]["tip"] = hash256(later)[::-1].hex()
        self.docs["observations"]["outpoints"][self.outpoint] = "spent"
        self.assertEqual(self.report()["spend"]["status"], "spent")

        anchor = bytes.fromhex(rows[0]["header"])
        fork = anchor[:4] + hash256(anchor) + hash256(b"offline alternate block") + anchor[68:]
        rows[1:] = [{"header": fork.hex(), "tx_count": 1}]
        report = self.report()
        self.assertEqual(report["inclusion"]["status"], "block_not_on_view")
        self.assertEqual(report["confirmations"]["status"], "unknown")
        self.assertEqual(report["spend"]["scope"], "different_tip")

    def test_duplicate_json_keys_are_rejected_at_input(self):
        path = self.path / "duplicate.json"
        raw = (FIXTURE / "observations.json").read_text()
        path.write_text(raw.replace('"unspent"', f'"unspent", "{self.outpoint}": "spent"'))
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            check(FIXTURE / "policy.json", FIXTURE / "snapshot.json", FIXTURE / "proof.json", self.outpoint,
                  observations_path=path)
