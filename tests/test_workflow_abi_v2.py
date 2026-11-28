"""Execute the experimental workflow ABI in a real WASI reactor."""
from copy import deepcopy
from hashlib import new, sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.bsv.transaction import Input, Output, Transaction, hash256, preimage_forkid
from fourthgraph.replay.workflow import TestKeys

ROOT = Path(__file__).resolve().parents[1]
PROFILE = "4thgraph.demo.p2pkh-two-step/1"
COUNTER_PROFILE = "4thgraph.pels-counter-published/1"


def hash160(raw):
    return new("ripemd160", sha256(raw).digest()).digest()


def p2pkh(raw):
    return bytes.fromhex("76a914") + hash160(raw) + bytes.fromhex("88ac")


def tx_json(tx):
    return {"version": tx.version, "inputs": [
        {"outpoint": x.outpoint().hex(), "script": x.script.hex(), "sequence": x.sequence}
        for x in tx.inputs], "outputs": [
        {"amount": x.value, "lock": x.script.hex()} for x in tx.outputs], "locktime": tx.locktime}


class WorkflowABITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        go = os.environ.get("FOURTHGRAPH_GO") or shutil.which("go")
        node = shutil.which("node")
        if not go or not node:
            raise unittest.SkipTest("requires Go 1.25+ with wasmexport and Node WASI")
        version = subprocess.run([go, "version"], capture_output=True, text=True)
        if version.returncode or not version.stdout.startswith("go version go1."):
            raise unittest.SkipTest("requires Go 1.25+ with wasmexport")
        minor = int(version.stdout.split("go1.", 1)[1].split(".", 1)[0].split()[0])
        if minor < 25:
            raise unittest.SkipTest("requires Go 1.25+ with wasmexport")
        cls.temp = TemporaryDirectory(prefix="4thgraph-abi-v2-")
        cls.wasm = Path(cls.temp.name) / "demo.wasm"
        env = dict(os.environ, GOOS="wasip1", GOARCH="wasm")
        subprocess.run([go, "build", "-buildmode=c-shared", "-o", str(cls.wasm),
                        "../../projects/workflow-examples/wasm-abi-v2/main.go"], cwd=ROOT / "sdk/go",
                       env=env, check=True, capture_output=True)
        cls.node = node
        cls.digest = sha256(cls.wasm.read_bytes()).hexdigest()
        cls.keys = TestKeys()

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "temp"):
            cls.temp.cleanup()

    def call(self, entry, request):
        return self.call_raw(entry, json.dumps(request))

    def call_raw(self, entry, raw):
        result = subprocess.run([self.node, "--no-warnings", str(ROOT / "src/fourthgraph/workflow/contract_runtime_v2.mjs"),
                                 str(self.wasm), self.digest, entry], input=raw, text=True,
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def request(self):
        keys = [self.keys.public["alice"], self.keys.public["bob"]]
        parents = [Transaction((Input(bytes([i + 1]) * 32, 0),), (Output(10000, p2pkh(key)),))
                   for i, key in enumerate(keys)]
        return {"profile": PROFILE, "continuation": {"stage": "start"},
                "inputs": [{"parent": tx_json(parent), "vout": 0, "pubkey": key.hex(),
                            "sequence": 0xffffffff, "sighash": mode}
                           for parent, key, mode in zip(parents, keys, (0xc3, 0x41))],
                "outputs": [{"amount": 9000, "pubkey_hash": hash160(key).hex()} for key in keys],
                "locktime": 0}, parents

    def test_describe_and_reference_preimages(self):
        desc = self.call("describe", {})
        self.assertEqual(desc["status"], "Description")
        self.assertIn("proofs", desc["unsupported"])
        request, parents = self.request()
        result = self.call("prepare", request)
        self.assertEqual(result["status"], "Prepared", result)
        prepared = result["prepared"]
        tx = Transaction(tuple(Input(parent.txid_wire(), 0) for parent in parents),
                         tuple(Output(out["amount"], bytes.fromhex("76a914" + out["pubkey_hash"] + "88ac"))
                               for out in request["outputs"]))
        self.assertEqual(prepared["candidate_sha256d"], hash256(tx.serialize()).hex())
        for i, sign_request in enumerate(prepared["signature_requests"]):
            expected = preimage_forkid(tx, i, 10000, parents[i].outputs[0].script,
                                       request["inputs"][i]["sighash"])
            self.assertEqual(sign_request["preimage"], expected.hex())
            self.assertEqual(sign_request["digest"], hash256(expected).hex())
            self.assertEqual(sign_request["outpoint"], tx.inputs[i].outpoint().hex())

    def test_invalid_fields_are_rejected_without_wasm_trap(self):
        request, _ = self.request()
        for vout in (0x80000000, 0xffffffff):
            changed = deepcopy(request)
            changed["inputs"][0]["vout"] = vout
            self.assertEqual(self.call("prepare", changed)["status"], "InvalidRequest")
        for path in (("inputs", 0, "vout"), ("inputs", 0, "sequence"), ("outputs", 0, "amount"), ("locktime",)):
            changed = deepcopy(request)
            current = changed
            for key in path[:-1]:
                current = current[key]
            del current[path[-1]]
            self.assertEqual(self.call("prepare", changed)["status"], "InvalidRequest")
        changed = deepcopy(request)
        changed["inputs"][0]["sighash"] = 0x61
        self.assertIn("sighash", self.call("prepare", changed)["detail"])

        for container, key in (("parent", "version"), ("parent", "locktime")):
            for replacement in ("missing", None):
                changed = deepcopy(request)
                target = changed["inputs"][0][container]
                if replacement == "missing":
                    del target[key]
                else:
                    target[key] = replacement
                self.assertEqual(self.call("prepare", changed)["status"], "InvalidRequest")
        for part, key in (("inputs", "sequence"), ("inputs", "outpoint"),
                          ("outputs", "amount"), ("outputs", "lock")):
            for replacement in ("missing", None):
                changed = deepcopy(request)
                target = changed["inputs"][0]["parent"][part][0]
                if replacement == "missing":
                    del target[key]
                else:
                    target[key] = replacement
                self.assertEqual(self.call("prepare", changed)["status"], "InvalidRequest")

    def test_duplicate_and_case_alias_keys_are_rejected(self):
        request, _ = self.request()
        raw = json.dumps(request)
        variants = [
            raw.replace('"profile":', '"profile":"wrong", "profile":', 1),
            raw.replace('"profile":', '"Profile":"wrong", "profile":', 1),
            raw.replace('"profile":', '"Profile":', 1),
            raw.replace('"sighash": 195', '"sighash": 65, "sighash": 195', 1),
            raw.replace('"sighash": 195', '"Sighash": 65, "sighash": 195', 1),
            raw.replace('"amount": 10000', '"amount": 1, "amount": 10000', 1),
            raw.replace('"amount": 10000', '"Amount": 1, "amount": 10000', 1),
        ]
        for variant in variants:
            with self.subTest(variant=variant[:100]):
                self.assertNotEqual(variant, raw)
                self.assertEqual(self.call_raw("prepare", variant)["status"], "InvalidRequest")

    def test_changed_candidate_and_authorization_rejected(self):
        request, _ = self.request()
        prepared = self.call("prepare", request)["prepared"]
        changed = deepcopy(request)
        changed["prepared"] = prepared
        changed["outputs"][0]["amount"] -= 1
        self.assertIn("differs", self.call("complete", changed)["detail"])
        changed = deepcopy(request)
        changed["prepared"] = prepared
        changed["authorizations"] = [{"request_id": x["request_id"], "signature_der": "00"}
                                      for x in prepared["signature_requests"]]
        self.assertIn("DER", self.call("complete", changed)["detail"])
        changed = deepcopy(request)
        changed["inputs"][1]["sighash"] = 0xc3
        changed_req = self.call("prepare", changed)["prepared"]["signature_requests"]
        self.assertNotEqual(prepared["signature_requests"][0]["request_id"], changed_req[0]["request_id"])

    def test_counter_template_and_two_serial_transactions(self):
        published = (ROOT / "projects/pels-counter/versions/v0.1.0/contract/template.script").read_bytes()
        manifest = json.loads((ROOT / "projects/pels-counter/versions/v0.1.0/contract/manifest.json").read_text())
        self.assertEqual(len(published), 705)
        self.assertEqual(sha256(published).hexdigest(), manifest["script"]["sha256"])
        self.assertEqual((ROOT / "sdk/go/workflowabi/pels-counter-v0.1.0.script").read_bytes(), published)
        built = self.call("prepare", {"profile": COUNTER_PROFILE, "operation": "instantiate", "state": 0,
                                      "amount": 10000})
        self.assertEqual(built["status"], "Template", built)
        self.assertEqual(bytes.fromhex(built["template"]["script_hex"]), published)
        self.assertEqual(built["template"]["template_sha256"], manifest["script"]["sha256"])
        self.assertEqual(built["template"]["code_sha256"], sha256(published[7:]).hexdigest())
        parent = Transaction((Input(bytes([4]) * 32, 0),), (Output(10000, published),))
        continuation = {"stage": "start"}
        for current in (0, 1):
            request = {"profile": COUNTER_PROFILE, "operation": "spend", "continuation": continuation,
                       "parent": tx_json(parent), "vout": 0, "sequence": 0xffffffff, "locktime": 0}
            result = self.call("prepare", request)
            self.assertEqual(result["status"], "Prepared", result)
            plan = result["prepared"]
            self.assertEqual((plan["current_state"], plan["next_state"]), (current, current + 1))
            expected_lock = published[:1] + (current + 1).to_bytes(4, "little") + published[5:]
            tx = Transaction((Input(parent.txid_wire(), 0),),
                             (Output(parent.outputs[0].value - 1000, expected_lock),))
            self.assertEqual(plan["transaction"], tx_json(tx))
            self.assertEqual(plan["preimage"], preimage_forkid(tx, 0, parent.outputs[0].value, published[7:], 0x41).hex())
            request["prepared"] = plan
            complete = self.call("complete", request)
            self.assertEqual(complete["status"], "Assembled", complete)
            parent = Transaction.parse(bytes.fromhex(complete["transaction_hex"]))
            self.assertEqual(parent.txid_wire().hex(), complete["txid_wire"])
            self.assertEqual(parent.outputs[0].script, expected_lock)
            continuation = complete["next"]
        self.assertEqual(continuation["predecessor_txid_wire"], parent.txid_wire().hex())
        self.assertEqual(continuation["output_indices"], [0])

    def test_counter_wrap_and_reject_tampering(self):
        instance = self.call("prepare", {"profile": COUNTER_PROFILE, "operation": "instantiate", "state": 0xffffffff,
                                        "amount": 1001})
        lock = bytes.fromhex(instance["template"]["script_hex"])
        parent = Transaction((Input(bytes([5]) * 32, 0),), (Output(1001, lock),))
        req = {"profile": COUNTER_PROFILE, "operation": "spend", "continuation": {"stage": "start"},
               "parent": tx_json(parent), "vout": 0, "sequence": 0xffffffff, "locktime": 0}
        prepared = self.call("prepare", req)["prepared"]
        self.assertEqual(prepared["next_state"], 0)
        bad = deepcopy(req)
        bad["prepared"] = deepcopy(prepared)
        bad["prepared"]["next_state"] = 9
        self.assertIn("differs", self.call("complete", bad)["detail"])
        bad = deepcopy(req)
        bad["parent"]["outputs"][0]["lock"] = "00" + bad["parent"]["outputs"][0]["lock"][2:]
        self.assertEqual(self.call("prepare", bad)["status"], "InvalidRequest")
        bad = deepcopy(req)
        bad["vout"] = 0xffffffff
        self.assertEqual(self.call("prepare", bad)["status"], "InvalidRequest")
        req["prepared"] = prepared
        self.assertEqual(self.call("complete", req)["next"]["stage"], "exhausted")


if __name__ == "__main__":
    unittest.main()
