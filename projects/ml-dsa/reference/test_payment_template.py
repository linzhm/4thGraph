"""Verify the packaged ML-DSA payment templates and their public key links."""

from hashlib import shake_256
from pathlib import Path
import subprocess
import sys
import unittest
import zlib

from fips204 import PARAMETER_SETS
from generate_payment_templates import build_artifact
from payment_template import artifact_path, key_header, locking_script, recognize_lock
from script import compile_payment_body
from template_artifact import decode_artifact, dump_artifact


_LINK_WITHOUT_COMPILER = """
import sys

sys.path.insert(0, sys.argv[1])

class ExcludeCompiler:
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith("fourthgraph.compiler") or fullname in {
            "script", "shake_script", "generate_payment_templates",
        }:
            raise ImportError(f"payment linker imported {fullname}")
        return None

sys.meta_path.insert(0, ExcludeCompiler())
from fips204 import PARAMETER_SETS
from payment_template import locking_script, recognize_lock

for parameters in PARAMETER_SETS:
    key = bytes(parameters.public_key_bytes)
    lock = locking_script(key)
    assert recognize_lock(lock)["publicKey"] == key.hex()
"""


class PaymentTemplateTests(unittest.TestCase):
    def test_links_payment_locks_without_compiler_imports(self):
        source = Path(__file__).resolve().parents[3] / "src"
        process = subprocess.run(
            [sys.executable, "-c", _LINK_WITHOUT_COMPILER, str(source)],
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(process.returncode, 0, process.stderr)

    def test_linked_locks_match_the_offline_compiler(self):
        for parameters in PARAMETER_SETS:
            keys = [bytes(parameters.public_key_bytes)]
            keys.extend(shake_256(seed).digest(parameters.public_key_bytes)
                        for seed in (b"payment template test key A", b"payment template test key B"))
            for index, key in enumerate(keys):
                with self.subTest(parameters=parameters.name, key=index):
                    self.assertEqual(locking_script(key), key_header(key) + compile_payment_body(key))

    def test_committed_artifacts_reproduce(self):
        for parameters in PARAMETER_SETS:
            with self.subTest(parameters=parameters.name):
                committed = decode_artifact(artifact_path(parameters).read_bytes())
                rebuilt = decode_artifact(build_artifact(parameters))
                self.assertEqual(committed, rebuilt)
                self.assertEqual(committed.template_hash, rebuilt.template_hash)

    def test_artifact_identity_and_corrupt_data(self):
        blob = dump_artifact(bytes(range(4)), (0, 2))
        raw = zlib.decompress(blob)
        artifact = decode_artifact(blob)
        self.assertEqual(artifact.template_hash, decode_artifact(zlib.compress(raw, level=1)).template_hash)
        for malformed in (blob[:-1], blob + b"\x00", zlib.compress(raw[:-4] + bytes(4))):
            with self.assertRaises(ValueError):
                decode_artifact(malformed)

    def test_recognition_checks_the_embedded_key_and_template_hash(self):
        for parameters in PARAMETER_SETS:
            with self.subTest(parameters=parameters.name):
                key = shake_256(b"payment template recognition key").digest(parameters.public_key_bytes)
                lock = locking_script(key)
                recognized = recognize_lock(lock)
                self.assertEqual(recognized["publicKey"], key.hex())
                self.assertEqual(recognized["template"], f"pure-{parameters.name.lower()}")
                template_hash = bytes.fromhex(recognized["templateSha256"])
                self.assertEqual(len(template_hash), 32)
                header = key_header(key)
                for field in (key, template_hash):
                    offset = header.index(field)
                    changed = lock[:offset] + bytes((lock[offset] ^ 1,)) + lock[offset + 1:]
                    self.assertIsNone(recognize_lock(changed))
                self.assertIsNone(recognize_lock(lock, bytes(parameters.public_key_bytes)))
                self.assertIsNone(recognize_lock(lock[:-1]))
