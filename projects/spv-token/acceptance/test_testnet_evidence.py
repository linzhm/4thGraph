"""Offline transport and attributed-state controls for the testnet adapter."""

from hashlib import sha256
import json
from pathlib import Path
import unittest
from urllib.error import URLError

from fourthgraph.bsv.transaction import Outpoint, hash256
from fourthgraph.replay.chain_evidence import MerkleProof, OutpointObservation
from testnet_evidence import NETWORK, TESTNET_SOURCE, preflight, replay, tsc_proof

PROFILE = json.loads(Path(__file__).with_name("testnet.json").read_bytes())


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
