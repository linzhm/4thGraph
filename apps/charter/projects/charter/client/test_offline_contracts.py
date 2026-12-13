"""Check the standalone preview and prover call shape without a wallet or backend."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from build_cli import build
from mint_events import compressed_key
from prepared_lifecycle_prover import LifecycleProver


class OfflineContracts(unittest.TestCase):
    def test_preview_without_site_packages(self):
        with TemporaryDirectory() as directory:
            cli = Path(directory) / "charter"
            build(Path(__file__).resolve().parents[3], cli)
            result = subprocess.run(
                [sys.executable, "-IS", str(cli), "testnet-desktop", "fixture"],
                check=True, capture_output=True, text=True, timeout=30,
            )
        report = json.loads(result.stdout)
        reference = report["charter_reference"]
        self.assertEqual(reference["output_sha256"],
                         "9361865384d24b8062c1b8a4dde8011ff88b733952bf50ef2636ad866a24f499")
        self.assertEqual((reference["build_lock"], reference["recognize"]), ("Built", "Match"))
        self.assertEqual((report["signing"], report["publication"]), ("not_run", "not_run"))

    def test_compressed_points(self):
        x = bytes.fromhex("79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")
        for prefix in (b"\x02", b"\x03"):
            self.assertEqual(compressed_key(prefix + x), prefix + x)
        for key in (x, b"\x04" + x, b"\x02" + bytes(32), b"\x03" + b"\xff" * 32):
            with self.assertRaises(ValueError):
                compressed_key(key)

    def test_statement_required_before_backend(self):
        session = LifecycleProver(None, None, None, None)
        with self.assertRaisesRegex(TypeError, "statement"):
            session.prove("offline", None, ())
        with self.assertRaisesRegex(ValueError, "statement"):
            session.prove("offline", None, (), statement=None)
        with patch("prepared_lifecycle_prover.lifecycle_witness", side_effect=ValueError("stop")) as witness:
            with self.assertRaisesRegex(ValueError, "stop"):
                session.prove("offline", None, (), statement=b"encoded")
            witness.assert_called_once_with(b"encoded", b"")
