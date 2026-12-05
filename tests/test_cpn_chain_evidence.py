from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.bsv.transaction import hash256
from fourthgraph.workflow.chain_evidence import check


REPO = Path(__file__).resolve().parents[1]
FIXTURE = REPO / "projects/workflow-examples/fixtures/chain-evidence"
OUTPOINT = "311ed92b163be73b715b7e5ea8e37242c1de2caaffaf0de644578f436109dde4:1"


class ChainEvidenceTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.scratch = Path(directory.name)
        self.documents = {}
        for name in ("policy", "snapshot", "proof", "observations"):
            self.documents[name] = json.loads((FIXTURE / f"{name}.json").read_text())

    def write(self, name):
        path = self.scratch / f"{name}.json"
        path.write_text(json.dumps(self.documents[name], sort_keys=True))
        return path

    def replay(self, *, with_observations=True, outpoint=OUTPOINT):
        snapshot = self.write("snapshot")
        self.documents["policy"]["snapshot_sha256"] = sha256(snapshot.read_bytes()).hexdigest()
        observation = self.write("observations") if with_observations else None
        return check(self.write("policy"), snapshot, self.write("proof"), outpoint, observations_path=observation)

    def test_public_command_replays_the_pinned_fixture(self):
        argv = [sys.executable, "-m", "fourthgraph.cli", "cpn", "verify-chain-evidence", "--outpoint", OUTPOINT]
        for option in ("policy", "snapshot", "proof", "observations"):
            argv.extend([f"--{option}", str(FIXTURE / f"{option}.json")])
        env = {**os.environ, "PYTHONPATH": str(REPO / "src")}
        result = subprocess.run(argv, cwd=self.scratch, env=env, capture_output=True, text=True, check=True)
        repeated = subprocess.run(argv, cwd=self.scratch, env=env, capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout, repeated.stdout)
        report = json.loads(result.stdout)
        self.assertEqual(report["headers"]["status"], "adopted")
        self.assertEqual(report["inclusion"]["status"], "included")
        self.assertEqual(report["confirmations"], {"status": "met", "required": 2, "count": 2})
        self.assertEqual(report["spend"]["status"], "unspent")
        self.assertEqual(report["spend"]["scope"], "adopted_tip")
        self.assertEqual(report["spend"]["tip"], report["headers"]["tip"])
        self.assertEqual(report["spend"]["sha256"], sha256((FIXTURE / "observations.json").read_bytes()).hexdigest())

    def test_confirmations_can_be_insufficient_when_inclusion_is_known(self):
        self.documents["policy"]["min_confirmations"] = 3
        report = self.replay()
        self.assertEqual(report["inclusion"]["status"], "included")
        self.assertEqual(report["confirmations"], {"status": "insufficient", "required": 3, "count": 2})
        self.assertEqual(report["spend"]["status"], "unspent")

    def test_unknown_outpoint_and_missing_observation_stay_unknown(self):
        missing = self.replay(with_observations=False)
        self.assertEqual(missing["confirmations"]["status"], "met")
        self.assertEqual(missing["spend"], {"status": "unknown", "reason": "observation_missing"})
        different_slot = self.replay(outpoint=OUTPOINT.removesuffix(":1") + ":2")
        self.assertEqual(different_slot["inclusion"]["status"], "included")
        self.assertEqual(different_slot["spend"]["status"], "unknown")
        self.assertEqual(different_slot["spend"]["reason"], "outpoint_missing")

    def test_wrong_network_and_unapproved_snapshot_are_rejected(self):
        snapshot = self.write("snapshot")
        report = check(FIXTURE / "policy.json", snapshot, FIXTURE / "proof.json", OUTPOINT)
        self.assertEqual(report["headers"]["reason"], "snapshot_digest_mismatch")
        self.documents["snapshot"]["network"] = "another-network"
        report = self.replay()
        self.assertEqual(report["headers"]["reason"], "network_mismatch")
        self.assertEqual(report["confirmations"]["status"], "unknown")
        self.assertEqual(report["spend"]["reason"], "no_adopted_tip")

    def test_pinned_snapshot_must_link_to_approved_anchor(self):
        self.documents["policy"]["anchor"] = "00" * 32
        self.assertEqual(self.replay()["headers"]["reason"], "anchor_mismatch")
        self.documents["policy"]["anchor"] = json.loads((FIXTURE / "policy.json").read_text())["anchor"]
        self.documents["snapshot"]["headers"].pop(1)
        self.assertEqual(self.replay()["headers"]["reason"], "header_link_mismatch")

    def test_merkle_proof_binds_leaf_position_and_branch_shape(self):
        proof = self.documents["proof"]
        index, siblings = proof["index"], proof["siblings"]
        controls = [(3, siblings), (0, siblings), (index, []), (index, [*siblings, "00" * 32]),
                    (index, ["00" * 32])]
        for position, branch in controls:
            with self.subTest(position=position, branch=branch):
                proof.update(index=position, siblings=branch)
                report = self.replay()
                self.assertEqual(report["inclusion"]["reason"], "merkle_proof_mismatch")
                self.assertEqual(report["confirmations"]["status"], "unknown")
                self.assertEqual(report["spend"]["status"], "unspent")
        proof.update(index=index, siblings=siblings)
        report = self.replay(outpoint="11" * 32 + ":1")
        self.assertEqual(report["inclusion"]["reason"], "merkle_proof_mismatch")

    def test_observation_must_come_from_the_named_source_and_network(self):
        observations = self.documents["observations"]
        observations["source"] = "another-observer"
        self.assertEqual(self.replay()["spend"]["reason"], "observation_source_mismatch")
        observations["source"] = self.documents["policy"]["observation_source"]
        observations["network"] = "another-network"
        self.assertEqual(self.replay()["spend"]["reason"], "observation_network_mismatch")

    def test_later_spend_requires_observation_at_the_new_tip(self):
        headers = self.documents["snapshot"]["headers"]
        previous = bytes.fromhex(headers[-1]["header"])
        header = previous[:4] + hash256(previous) + hash256(b"later fixture spend") + previous[68:]
        headers.append({"header": header.hex(), "tx_count": 1})
        stale = self.replay()
        self.assertEqual(stale["confirmations"]["count"], 3)
        self.assertEqual(stale["spend"]["status"], "unknown")
        self.assertEqual(stale["spend"]["reason"], "observation_tip_mismatch")

        observations = self.documents["observations"]
        observations["tip"] = hash256(header)[::-1].hex()
        observations["outpoints"][OUTPOINT] = "spent"
        spent = self.replay()
        self.assertEqual(spent["spend"]["status"], "spent")
        self.assertEqual(spent["spend"]["tip"], spent["headers"]["tip"])

    def test_reorg_demotes_inclusion_and_old_observation_at_same_height(self):
        headers = self.documents["snapshot"]["headers"]
        anchor = bytes.fromhex(headers[0]["header"])
        fork = anchor[:4] + hash256(anchor) + hash256(b"fork block") + anchor[68:]
        fork_tip = fork[:4] + hash256(fork) + hash256(b"fork tip") + fork[68:]
        headers[1:] = [{"header": header.hex(), "tx_count": 1} for header in (fork, fork_tip)]
        report = self.replay()
        self.assertEqual(report["headers"]["height"], 102)
        self.assertEqual(report["headers"]["status"], "adopted")
        self.assertEqual(report["inclusion"]["reason"], "block_outside_snapshot")
        self.assertEqual(report["confirmations"], {"status": "unknown", "required": 2})
        self.assertEqual(report["spend"]["status"], "unknown")
        self.assertEqual(report["spend"]["reason"], "observation_tip_mismatch")

    def test_duplicate_observation_keys_are_rejected(self):
        observation = self.write("observations")
        document = observation.read_text().replace('"unspent"', f'"unspent", "{OUTPOINT}": "spent"')
        observation.write_text(document)
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            check(FIXTURE / "policy.json", FIXTURE / "snapshot.json", FIXTURE / "proof.json", OUTPOINT,
                  observations_path=observation)
