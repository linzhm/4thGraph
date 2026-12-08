"""Exercise the real Path project WASM against Python and altered candidates."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from build_character_path import build
from namespace_project.path import PathState, tx
from namespace_project.path_wasm import CharacterPathWasm
from test_character_path import inputs, sample

ROOT = Path(__file__).resolve().parents[3]


class PathWasmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory(prefix="character-path-wasm-test-")
        package = Path(cls.tmp.name) / "package"
        digest = build(ROOT, package)["package"]["sha256"]
        cls.root, cls.path = sample()
        cls.wasm = CharacterPathWasm(package / "manifest.json", digest, cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_witness_matches_python_at_variable_script_offsets(self):
        for prefix, branch in ((b"", "m"), (b"a" * 38, "b"), (b"a" * 39, "b"), (b"ab", "-")):
            with self.subTest(prefix_length=len(prefix), branch=branch):
                parent, funding, signer = inputs(self.path, 1)
                parent = replace(parent, outputs=(self.path.path(PathState(prefix)),))
                if len(prefix) == 38:
                    self.assertEqual(parent.outputs[0].script[:1], b"\x4b")  # 75-byte direct push
                if len(prefix) == 39:
                    self.assertEqual(parent.outputs[0].script[:2], b"\x4c\x4c")  # 76-byte PUSHDATA1
                candidate = self.path.candidate(parent, 0, funding, 0, branch)
                p = self.path.sign(candidate, parent, funding, branch, signer, min_fee=1, max_fee=30000)
                w = self.wasm.sign(candidate, parent, funding, branch, signer, min_fee=1, max_fee=30000)
                self.assertEqual(w.serialize(), p.serialize())

    def test_altered_inputs_outputs_branch_and_fee_fail(self):
        parent, funding, signer = inputs(self.path, 1)
        candidate = self.path.candidate(parent, 0, funding, 0, "m")
        request = self.wasm.request(parent, funding, candidate, "m", 1, 30000)
        approved = self.wasm.prepare(request, parent, funding, candidate)
        for field, value in (("parent_tx", funding.serialize().hex()), ("funding_tx", parent.serialize().hex()),
                             ("branch", "b"), ("min_fee_sats", 30000)):
            bad = deepcopy(request); bad[field] = value
            self.assertNotEqual(self.wasm.host.call("prepare_spend", bad).get("status"), "Prepared", field)
            with self.assertRaises(ValueError): self.wasm.witness(bad, approved)
        bad = deepcopy(request); bad["max_fee_sats"] -= 1
        self.assertEqual(self.wasm.host.call("prepare_spend", bad).get("status"), "Prepared")
        with self.assertRaises(ValueError): self.wasm.witness(bad, approved)
        bad = deepcopy(request); bad["transaction"]["outputs"][0]["amount"] += 1
        self.assertNotEqual(self.wasm.host.call("prepare_spend", bad).get("status"), "Prepared")
        with self.assertRaises(ValueError): self.wasm.witness(bad, approved)
        for index in (0, 1):
            bad = deepcopy(request)
            outpoint = bad["transaction"]["inputs"][index]["outpoint"]
            bad["transaction"]["inputs"][index]["outpoint"] = "ff" + outpoint[2:]
            self.assertNotEqual(self.wasm.host.call("prepare_spend", bad).get("status"), "Prepared")
            with self.assertRaises(ValueError): self.wasm.witness(bad, approved)
        bad = deepcopy(request); bad["prevout"]["amount"] += 1
        self.assertNotEqual(self.wasm.host.call("prepare_spend", bad).get("status"), "Prepared")
        bad = deepcopy(approved); bad["prepared"]["digest"] = "00" * 32
        with self.assertRaises(ValueError): self.wasm.witness(request, bad)

    def test_reject_unapproved_policy_and_invalid_branch(self):
        parent, funding, signer = inputs(self.path, 1)
        candidate = self.path.candidate(parent, 0, funding, 0, "m")
        for branch in ("-", "中", "", "aa"):
            r = self.wasm.request(parent, funding, candidate, branch, 1, 30000)
            self.assertNotEqual(self.wasm.host.call("prepare_spend", r).get("status"), "Prepared")
        with self.assertRaises(ValueError):
            CharacterPathWasm(self.wasm.host.module.parent / "manifest.json", self.wasm.host.digest,
                              replace(self.path, path_amount=self.path.path_amount + 1))

    def test_reject_unbounded_or_trailing_parent_bytes(self):
        parent, funding, _ = inputs(self.path, 1)
        candidate = self.path.candidate(parent, 0, funding, 0, "m")
        request = self.wasm.request(parent, funding, candidate, "m", 1, 30000)
        for raw in (parent.serialize() + b"\x00", bytes(2_000_001)):
            bad = deepcopy(request); bad["parent_tx"] = raw.hex()
            self.assertEqual(self.wasm.host.call("prepare_spend", bad).get("status"), "InvalidPrevious")


if __name__ == "__main__":
    unittest.main()
