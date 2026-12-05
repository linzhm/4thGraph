"""Offline transport and attributed-state controls for the testnet adapter."""

import builtins
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import URLError

from fourthgraph.bsv.transaction import Outpoint, hash256
from fourthgraph.replay.chain_evidence import MerkleProof, OutpointObservation
import run
import testnet_evidence
from testnet_evidence import NETWORK, TESTNET_SOURCE, preflight, replay, tsc_proof

PROFILE = json.loads(Path(__file__).with_name("testnet.json").read_bytes())


class TestTestnetLaunch(unittest.TestCase):
    def test_checks_checkout_before_loading_adapter(self):
        original_import = builtins.__import__
        original_path = sys.path.copy()
        cases = (
            (run.TESTNET_TOOLCHAIN, "", True),
            (run.TOOLCHAIN, "", False),
            (run.TESTNET_TOOLCHAIN, " M tracked.txt\n", False),
        )
        for head, changes, approved in cases:
            with self.subTest(head=head, changes=changes), TemporaryDirectory() as folder:
                checkout = Path(folder) / "checkout"
                output = Path(folder) / "report"
                checkout_src = str(checkout / "src")
                replies = {("rev-parse", "HEAD"): head + "\n", ("status", "--porcelain"): changes}
                calls = []

                def git(command, *, text):
                    self.assertEqual(command[:3], ["git", "-C", str(checkout)])
                    self.assertTrue(text)
                    self.assertEqual(sys.path, original_path)
                    args = tuple(command[3:])
                    calls.append(args)
                    return replies[args]

                def load(name, *args, **kwargs):
                    if name == "testnet_evidence":
                        self.assertEqual(sys.path[0], checkout_src)
                        calls.append("import")
                    return original_import(name, *args, **kwargs)

                def offline(profile):
                    calls.append("preflight")
                    self.assertEqual(profile, PROFILE)
                    return preflight(profile, lambda *_: b'{"chain":"main"}')

                with patch.object(run.subprocess, "check_output", git), \
                        patch.object(testnet_evidence, "preflight", offline), \
                        patch.object(builtins, "__import__", load):
                    if approved:
                        report = run.run_testnet(checkout, output)
                        self.assertEqual(report["chain_toolchain_revision"], run.TESTNET_TOOLCHAIN)
                        self.assertEqual(report["diagnostic"], "provider network mismatch")
                    else:
                        with self.assertRaisesRegex(ValueError, "use a clean chain evidence checkout"):
                            run.run_testnet(checkout, output)
                        self.assertFalse(output.exists())
                self.assertEqual(calls, [*replies, *(["import", "preflight"] if approved else [])])
                self.assertEqual(sys.path, original_path)


class TestTestnetEvidence(unittest.TestCase):
    def test_network_mismatch_does_not_read_headers(self):
        paths = []

        def get(source, path):
            self.assertEqual(source, TESTNET_SOURCE)
            paths.append(path)
            return b'{"chain":"main"}'

        self.assertEqual(preflight(PROFILE, get)["diagnostic"], "provider network mismatch")
        self.assertEqual(paths, ["/chain/info"])

    def test_invalid_source_fails_before_read(self):
        with self.assertRaisesRegex(ValueError, "explicit BSV testnet sources"):
            preflight({**PROFILE, "header_source": TESTNET_SOURCE.replace("/test", "/main")},
                      lambda *_: self.fail("unexpected network request"))

    def test_timeout_and_transport_error(self):
        for error, expected in ((URLError(TimeoutError()), "timeout"),
                                (URLError("offline"), "source_unavailable")):
            with self.subTest(expected=expected):
                def get(*_):
                    raise error
                report = preflight(PROFILE, get)
                self.assertEqual((report["status"], report["diagnostic"], report["token_acceptance"]),
                                 ("unavailable", expected, "not_run"))

    def test_bad_merkle_reference_and_shape(self):
        txid, block = sha256(b"tx").digest(), sha256(b"block").digest()
        record = {"index": 0, "txOrId": txid[::-1].hex(), "target": block[::-1].hex(), "nodes": []}
        self.assertEqual(tsc_proof(txid, block, 1, record), MerkleProof(block, 0, 1, ()))
        with self.assertRaisesRegex(ValueError, "reference mismatch"):
            tsc_proof(txid, block, 1, {**record, "target": "00" * 32})
        with self.assertRaisesRegex(ValueError, "duplicate marker mismatch"):
            tsc_proof(txid, block, 2, {**record, "nodes": ["*"]})

    def test_inclusion_and_status_across_tips(self):
        txid = sha256(b"inert transaction").digest()
        block = bytes(36) + txid + bytes(12)
        checkpoint = hash256(block)
        new_header = bytes(4) + checkpoint + bytes(44)
        successor = hash256(new_header)
        profile = {**PROFILE, "checkpoint": {"height": 100, "hash": checkpoint[::-1].hex()},
                   "observation_source": "reviewer snapshot"}
        outpoint = Outpoint(txid, 0)
        proof = MerkleProof(checkpoint, 0, 1, ())
        before = OutpointObservation(NETWORK, checkpoint, outpoint, "reviewer snapshot", "before", "unspent")
        after = OutpointObservation(NETWORK, successor, outpoint, "reviewer snapshot", "after", "spent")

        cases = (
            (checkpoint, (block,), before, NETWORK, "unspent", "at_adopted_tip", 1),
            (successor, (block, new_header), None, NETWORK, "unknown", "missing", 2),
            (successor, (block, new_header), before, NETWORK, "unknown", "different_tip", 2),
            (successor, (block, new_header), after, NETWORK, "spent", "at_adopted_tip", 2),
            (checkpoint, (block,), before, "bsv-mainnet", "unknown", "tip_unavailable", None),
        )
        for tip, headers, observation, network, status, scope, depth in cases:
            with self.subTest(status=status, scope=scope):
                report = replay(profile, tip, headers, outpoint, proof, observation, network=network)
                self.assertEqual((report.observed_status, report.observation_scope, report.confirmations),
                                 (status, scope, depth))


if __name__ == "__main__":
    unittest.main()
