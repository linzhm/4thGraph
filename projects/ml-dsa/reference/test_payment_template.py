"""Verify the packaged ML-DSA payment templates and their public key links."""

from hashlib import shake_256
from importlib.util import find_spec
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

from fourthgraph.bsv.script import asm, number, push, script_operations
from fourthgraph.wallet.ml_dsa import payment_template
from fourthgraph.wallet.ml_dsa.fips204 import PARAMETER_SETS, scaled_verification_key_rows, verification_key_rows
from fourthgraph.wallet.ml_dsa.payment_template import artifact_path, key_header, locking_script, recognize_lock
from fourthgraph.wallet.ml_dsa.polynomial import DEGREE, MODULUS, ntt
from fourthgraph.wallet.ml_dsa.template_artifact import (
    POLYNOMIAL_TEMPLATE_TAG, POLYNOMIAL_T1_TEMPLATE_TAG, decode_artifact, dump_artifact,
)

from generate_payment_templates import build_artifact
from script import compile_payment_body


_WALLET_WITHOUT_REFERENCE = """
from importlib.machinery import PathFinder
from pathlib import Path
import sys

checkout = Path(sys.argv[1])
reference = checkout / "projects/ml-dsa/reference"
sys.path[:0] = [str(checkout / "src"), str(checkout)]

class RuntimeOnly:
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith(("fourthgraph.compiler", "wasmtime", "tx_engine")):
            raise ImportError(f"payment runtime imported {fullname}")
        spec = PathFinder.find_spec(fullname, path)
        if spec is not None and spec.origin and Path(spec.origin).resolve().is_relative_to(reference):
            raise ImportError(f"payment runtime imported a reference module: {fullname}")

sys.meta_path.insert(0, RuntimeOnly())
from sdk.python.bridge import run
from fourthgraph.wallet.ml_dsa.fips204 import PARAMETER_SETS

def request(operation, options, **fields):
    return run({"protocol": 1, "project": "ml-dsa", "operation": operation, "request": options, **fields})

for profile in PARAMETER_SETS:
    key = bytes(profile.public_key_bytes).hex()
    lock = request("createLock", {"publicKey": key})
    recognized = request("recognizeLock", {"script": lock})
    assert recognized["publicKey"] == key
    assert recognized["template"] == "pure-" + profile.name.lower()
    assert str(reference) not in sys.path
    for sighash in (0x41, 0x61):
        payment = {
            "prevout": {"txid": "11" * 32, "vout": 0, "valueSats": "2000", "script": lock},
            "outputs": [{"valueSats": "1900", "script": "51"}],
            "feeSats": "100",
            "publicKey": key,
            "sighash": sighash,
            "chronicleActive": sighash == 0x61,
        }
        prepared = request("prepareWallet", payment)
        assert prepared["algorithm"] == recognized["template"]
        assert prepared["payloadKind"] == "message"
        assert len(prepared["arguments"]) == 1 and len(bytes.fromhex(prepared["arguments"][0])) == 32
        try:
            request("finishWallet", payment, arguments=prepared["arguments"], signature="00" * profile.signature_bytes)
        except ValueError as error:
            assert f"invalid {profile.name} signature from external signer" == str(error)
        else:
            raise AssertionError("wallet accepted an invalid external signature")
"""


class PaymentTemplateTests(unittest.TestCase):
    def assert_polynomial_operands(self, operands, expected):
        for operand, frequency in zip(operands, expected, strict=True):
            block = operand[3:]
            self.assertEqual(len(block), 3 * DEGREE)
            self.assertEqual(operand, push(block))
            values = [int.from_bytes(block[offset:offset + 3], "little")
                      for offset in range(0, len(block), 3)]
            self.assertLess(max(values), MODULUS)
            self.assertEqual(ntt(values), frequency)

    def test_wallet_bridge_operates_without_reference_or_compiler_imports(self):
        checkout = Path(__file__).resolve().parents[3]
        with TemporaryDirectory() as directory:
            process = subprocess.run(
                [sys.executable, "-I", "-c", _WALLET_WITHOUT_REFERENCE, str(checkout)],
                cwd=directory,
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

    def test_linked_slots_pack_each_column_with_row_zero_first(self):
        for parameters in PARAMETER_SETS:
            with self.subTest(parameters=parameters.name):
                key = shake_256(b"grouped ML-DSA template slots").digest(parameters.public_key_bytes)
                template = decode_artifact(artifact_path(parameters).read_bytes())
                rows = scaled_verification_key_rows(key)
                columns = parameters.columns + 1
                operands = []
                for index in range(DEGREE):
                    for column in range(columns):
                        block = b"".join(row[column][index].to_bytes(3, "little") for row in rows)
                        operands.append(number(int.from_bytes(block, "little")))
                operands.append(push(shake_256(key).digest(64) + b"\x00\x00"))
                self.assertEqual(len(template.offsets), DEGREE * columns + 1)
                expected = bytearray(key_header(key))
                start = 0
                for offset, operand in zip(template.offsets, operands, strict=True):
                    expected.extend(template.script[start:offset])
                    expected.extend(operand)
                    start = offset + 1
                expected.extend(template.script[start:])
                self.assertEqual(locking_script(key), bytes(expected))

    def test_polynomial_snapshot_links_unscaled_rows_without_replacing_default(self):
        with TemporaryDirectory() as directory:
            location = Path(directory)
            for parameters in PARAMETER_SETS:
                with self.subTest(parameters=parameters.name):
                    key = shake_256(b"polynomial ML-DSA template slots").digest(parameters.public_key_bytes)
                    current = locking_script(key)
                    count = parameters.rows * (parameters.columns + 1) + 1
                    path = location / artifact_path(parameters).name
                    path.write_bytes(dump_artifact(asm("OP_RESERVED") * count, range(count),
                                                   storage_tag=POLYNOMIAL_TEMPLATE_TAG))
                    template = payment_template.read_payment_template(parameters, path)
                    linked = locking_script(key, template=template)
                    header, drop, *operands, prefix = script_operations(linked)
                    self.assertEqual(drop, asm("OP_DROP"))
                    self.assertTrue(header.endswith(bytes.fromhex(template.template_hash) + key))
                    self.assertEqual(prefix, push(shake_256(key).digest(64) + b"\x00\x00"))
                    expected = (polynomial for row in verification_key_rows(key) for polynomial in row)
                    self.assert_polynomial_operands(operands, expected)
                    self.assertEqual(locking_script(key), current)
                    self.assertIsNone(recognize_lock(linked))
                    with patch.object(payment_template, "TEMPLATE_DIR", location):
                        payment_template._template.cache_clear()
                        try:
                            self.assertEqual(locking_script(key), linked)
                            self.assertEqual(recognize_lock(linked)["templateSha256"], template.template_hash)
                        finally:
                            payment_template._template.cache_clear()
                    self.assertEqual(locking_script(key), current)

    def test_polynomial_t1_snapshot_links_matrix_only_and_keeps_header(self):
        with TemporaryDirectory() as directory:
            for parameters, count in zip(PARAMETER_SETS, (17, 31, 57), strict=True):
                with self.subTest(parameters=parameters.name):
                    key = shake_256(b"polynomial ML-DSA key header").digest(parameters.public_key_bytes)
                    path = Path(directory) / artifact_path(parameters).name
                    script = asm("OP_TOALTSTACK") + asm("OP_RESERVED") * count
                    path.write_bytes(dump_artifact(script, range(1, count + 1), storage_tag=POLYNOMIAL_T1_TEMPLATE_TAG))
                    template = payment_template.read_payment_template(parameters, path)
                    self.assertEqual(len(template.offsets), count)
                    linked = locking_script(key, template=template)
                    header, consumer, *operands, prefix = script_operations(linked)
                    self.assertEqual(header, push(b"4thGraph/ML-DSA/payment\x01"
                                                  + bytes.fromhex(template.template_hash) + key))
                    self.assertEqual(consumer, asm("OP_TOALTSTACK"))
                    self.assertEqual(prefix, push(shake_256(key).digest(64) + b"\x00\x00"))
                    expected = (polynomial for row in verification_key_rows(key) for polynomial in row[1:])
                    self.assert_polynomial_operands(operands, expected)
                    self.assertIsNone(recognize_lock(linked))
                    self.assertEqual(recognize_lock(linked, template=template), {
                        "template": f"pure-{parameters.name.lower()}",
                        "publicKey": key.hex(),
                        "templateSha256": template.template_hash,
                    })
                    self.assertIsNone(recognize_lock(linked, bytes(parameters.public_key_bytes), template=template))
                    self.assertIsNone(recognize_lock(linked + asm("OP_NOP"), template=template))

    @unittest.skipUnless(find_spec("wasmtime"), "requires Python wasmtime")
    def test_compiler_bundle_links_polynomial_t1_wallet_templates(self):
        from fourthgraph.compiler.api import BuildRequest, build

        project = Path(__file__).resolve().parents[1]
        request = BuildRequest.read(json.loads((project / "build-request-polynomial-t1.json").read_bytes()),
                                    directory=project)
        with TemporaryDirectory() as temporary:
            output = Path(temporary) / "bundle"
            templates = build(request, output=output)["package"]["script_templates"]
            for parameters, count in zip(PARAMETER_SETS, (17, 31, 57), strict=True):
                with self.subTest(parameters=parameters.name):
                    files = templates[parameters.name.lower()]
                    template = payment_template.read_payment_template(parameters, output / files["compressed"])
                    self.assertEqual(template.storage_tag, POLYNOMIAL_T1_TEMPLATE_TAG)
                    self.assertEqual(len(template.offsets), count)
                    self.assertEqual(files["template_sha256"], template.template_hash)
                    key = bytes(parameters.public_key_bytes)
                    lock = locking_script(key, template=template)
                    self.assertEqual(recognize_lock(lock, template=template)["publicKey"], key.hex())
                    self.assertIsNone(recognize_lock(lock))

    def test_current_marker_rejects_invalid_slot_layouts(self):
        parameters = PARAMETER_SETS[0]
        columns = parameters.columns + 1
        grouped_count = DEGREE * columns + 1
        scalar_count = DEGREE * parameters.rows * columns + 1
        marker = asm("OP_RESERVED")
        layouts = {
            "scalar": (marker * scalar_count, range(scalar_count)),
            "push-data": (marker * (grouped_count - 1) + push(marker), (*range(grouped_count - 1), grouped_count)),
        }
        self.addCleanup(payment_template._template.cache_clear)
        with TemporaryDirectory() as directory:
            for name, (script, offsets) in layouts.items():
                location = Path(directory) / name
                location.mkdir()
                with self.subTest(layout=name), patch.object(payment_template, "TEMPLATE_DIR", location):
                    artifact_path(parameters).write_bytes(dump_artifact(script, offsets))
                    payment_template._template.cache_clear()
                    with self.assertRaisesRegex(ValueError, "invalid .* payment template slots"):
                        key_header(bytes(parameters.public_key_bytes))

    def test_committed_artifacts_reproduce(self):
        for parameters in PARAMETER_SETS:
            with self.subTest(parameters=parameters.name):
                committed = decode_artifact(artifact_path(parameters).read_bytes())
                rebuilt = decode_artifact(build_artifact(parameters))
                self.assertEqual(committed, rebuilt)
                self.assertEqual(committed.template_hash, rebuilt.template_hash)

    @unittest.skipUnless(find_spec("wasmtime"), "requires Python wasmtime")
    def test_compiler_bundle_reproduces_all_wallet_templates(self):
        from fourthgraph.compiler.api import BuildRequest, build

        project = Path(__file__).resolve().parents[1]
        request = BuildRequest.read(json.loads((project / "build-request.json").read_bytes()), directory=project)
        with TemporaryDirectory() as temporary:
            output = Path(temporary) / "bundle"
            receipt = build(request, output=output)
            self.assertTrue((output / "contract.wasm").is_file())
            self.assertTrue((output / "abi.json").is_file())
            templates = receipt["package"]["script_templates"]
            self.assertEqual(set(templates), {profile.name.lower() for profile in PARAMETER_SETS})
            for parameters in PARAMETER_SETS:
                with self.subTest(parameters=parameters.name):
                    files = templates[parameters.name.lower()]
                    archive = decode_artifact(artifact_path(parameters).read_bytes())
                    packaged = decode_artifact((output / files["compressed"]).read_bytes())
                    slots = json.loads((output / files["slots"]).read_bytes())
                    self.assertEqual(packaged, archive)
                    self.assertEqual(files["template_sha256"], archive.template_hash)
                    self.assertEqual((output / files["script"]).read_bytes(), archive.script)
                    self.assertEqual(tuple(slots["offsets"]), archive.offsets)

    def test_artifact_identity_and_corrupt_data(self):
        blob = dump_artifact(bytes(range(4)), (0, 2))
        raw = zlib.decompress(blob)
        self.assertEqual(raw[:8], b"MLDSATP2")
        artifact = decode_artifact(blob)
        self.assertEqual(artifact.template_hash, decode_artifact(zlib.compress(raw, level=1)).template_hash)
        with self.assertRaisesRegex(ValueError, "unknown Script template artifact tag"):
            decode_artifact(zlib.compress(b"MLDSATP1" + raw[8:]))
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
