"""Accept the native and WASI builds through their public Python CLI."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "python/namespace.py"
BACKENDS = ("native", "wasm")


def invoke(backend, request=None, path="-"):
    return subprocess.run(
        [sys.executable, str(CLI), "--backend", backend, str(path)],
        input=request,
        capture_output=True,
        cwd=ROOT,
        timeout=20,
        check=False,
    )


def replay_request(example):
    return {
        "command": "replay",
        "policy": example["policy"],
        "target": example["target"],
        "blocks": example["blocks"],
    }


def verify_request(example, checkpoint, proof):
    return {
        "command": "verify",
        "checkpoint": checkpoint,
        "label": example["label"],
        "query": example["query"],
        "proof": proof,
    }


class RunnerAcceptanceTests(unittest.TestCase):
    def response_bytes(self, request):
        payload = request if isinstance(request, bytes) else json.dumps(request).encode()
        results = [invoke(backend, payload) for backend in BACKENDS]
        for result in results:
            self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(results[0].stdout, results[1].stdout)
        return results[0].stdout

    def response(self, request):
        return json.loads(self.response_bytes(request))

    def assert_rejected(self, request, reason):
        for backend in BACKENDS:
            with self.subTest(backend=backend):
                result = invoke(backend, json.dumps(request).encode())
                self.assertEqual(result.returncode, 1, result.stderr.decode())
                self.assertEqual(result.stdout, b"")
                self.assertIn(reason, result.stderr.decode())

    def test_demo_covers_current_expired_and_reallocated_states(self):
        demo = self.response({"command": "demo"})
        self.assertTrue(demo["stale_proof_rejected"])
        self.assertEqual(demo["current"]["status"], "record")
        self.assertEqual(demo["expired"]["status"], "expired")
        self.assertEqual(demo["reallocated"]["entry"]["output"]["generation"], 2)

    def test_piped_example_verifies_against_replayed_checkpoint(self):
        example_bytes = self.response_bytes({"command": "example"})
        example = json.loads(example_bytes)
        proof = self.response(example_bytes)
        checkpoint = self.response(replay_request(example))
        lookup = self.response(verify_request(example, checkpoint, proof))
        self.assertEqual(lookup["status"], "record")
        self.assertEqual(lookup["value"], proof["record"]["value"])

    def test_old_valid_state_cannot_pass_as_current(self):
        example = self.response({"command": "example"})
        old_request = {
            **example,
            "blocks": example["blocks"][:2],
            "target": example["blocks"][2]["previous"],
            "query": None,
            "records": None,
        }
        old_proof = self.response(old_request)
        old_checkpoint = self.response(replay_request(old_request))
        current_checkpoint = self.response(replay_request(example))
        old_lookup = self.response(verify_request(old_request, old_checkpoint, old_proof))
        self.assertEqual(old_lookup["status"], "active")
        self.assert_rejected(
            verify_request(old_request, current_checkpoint, old_proof),
            "proof does not match the selected checkpoint",
        )
        old_proof["checkpoint"] = current_checkpoint
        self.assert_rejected(
            verify_request(old_request, current_checkpoint, old_proof),
            "invalid name state proof",
        )

    def test_tampered_zone_record_is_rejected(self):
        example = self.response({"command": "example"})
        proof = self.response(example)
        checkpoint = self.response(replay_request(example))
        proof["record"]["value"] += "-tampered"
        self.assert_rejected(
            verify_request(example, checkpoint, proof),
            "invalid zone record proof",
        )

    def test_json_file_request_matches_stdin(self):
        request = {"command": "zone_root", "records": []}
        expected = self.response_bytes(request)
        with tempfile.TemporaryDirectory(prefix="yns runner acceptance ") as directory:
            path = Path(directory) / "zone request.json"
            path.write_text(json.dumps(request), encoding="utf-8")
            for backend in BACKENDS:
                with self.subTest(backend=backend):
                    result = invoke(backend, path=path)
                    self.assertEqual(result.returncode, 0, result.stderr.decode())
                    self.assertEqual(result.stdout, expected)


if __name__ == "__main__":
    unittest.main()
