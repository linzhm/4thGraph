"""Check the local regtest's manifest and signer boundaries."""
from hashlib import sha256
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "fourthgraph/paired_auction"))
from zone_regtest import _approved_namespace, _fixture_signature, _funding_signer, _key


class NamespaceZoneRegtestTests(unittest.TestCase):
    def test_all_four_separately_supplied_approvals_are_required(self):
        names = ("YNS_NAMESPACE_PAIR_MANIFEST", "YNS_NAMESPACE_PAIR_SHA256",
                 "YNS_NAMESPACE_LEASE_MANIFEST", "YNS_NAMESPACE_LEASE_SHA256")
        with TemporaryDirectory() as directory:
            pair = Path(directory) / "pair.json"
            lease = Path(directory) / "lease.json"
            pair.write_text("{}")
            lease.write_text("{}")
            values = dict(zip(names, (str(pair), "a" * 64, str(lease), "b" * 64), strict=True))
            for missing in names:
                with self.subTest(missing=missing), patch.dict(os.environ, values, clear=True):
                    del os.environ[missing]
                    with self.assertRaisesRegex(ValueError, "separately approved"):
                        _approved_namespace()
            with patch.dict(os.environ, values, clear=True):
                self.assertEqual(_approved_namespace(), (pair.resolve(), "a" * 64, lease.resolve(), "b" * 64))

    def test_public_fixture_signer_signs_only_the_callback_digest(self):
        private, public, _ = fixture = _key(20)
        digest = sha256(b"frozen candidate").digest()
        witness = _funding_signer(fixture, lambda value: bytes([len(value)]) + value)(None, None, 1, digest)
        signature = witness[1:]
        self.assertEqual(witness[0], len(signature))
        self.assertEqual(signature[-1], 0x41)
        self.assertEqual(signature, _fixture_signature(private, digest))
        private.public_key().verify(signature[:-1], digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
        with self.assertRaises(InvalidSignature):
            private.public_key().verify(signature[:-1], sha256(b"other candidate").digest(),
                                        ec.ECDSA(utils.Prehashed(hashes.SHA256())))
        self.assertEqual(len(public), 33)


if __name__ == "__main__":
    unittest.main()
