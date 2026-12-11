"""Build standalone proof-output spends with the Forth/WASM client and replay them offline."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter

from wasmtime import Instance, Module, Store

from fourthgraph.bsv.script import push, script_operations
from fourthgraph.bsv.transaction import Input, Output, Transaction, hash256, preimage_all

from check_checksig_dleq import challenge
from check_checksig_multiply import FIELD, ORDER, multiply, packet
from check_reveal_script import affine, bindings, witness
from check_signed_private_spends import Receipt, SEATS, compile_forth, run_plan, source, test_key
from setup_race import p2pkh

PROJECT = Path(__file__).resolve().parents[1]


class RevealClient:
    def __init__(self, package):
        self.code = (package / "contract.wasm").read_bytes()
        abi = json.loads((package / "abi.json").read_text())
        self.request = abi["memory"]["input_base"]
        self.store = Store()
        self.exports = Instance(self.store, Module(self.store.engine, self.code), []).exports(self.store)
        self.memory = self.exports["memory"]

    def call(self, word, request, capacity=12000, *, overlap=False):
        output = self.request + len(request) + 16 if not overlap else self.request + 1
        shortage = output + capacity - self.memory.data_len(self.store)
        if shortage > 0:
            self.memory.grow(self.store, (shortage + 65535) // 65536)
        self.memory.write(self.store, request, self.request)
        length = self.exports[word](self.store, self.request, len(request), output, capacity)
        assert 0 <= length <= capacity
        return bytes(self.memory.read(self.store, output, output + length))


def statement(params):
    return params["reveal-context"] + params["reveal-key"] + params["reveal-c1"]


def reference_unlock(params, proof, preimage):
    key, cipher = params["reveal-key"], params["reveal-c1"]
    e = challenge(params["reveal-context"], key, cipher, proof)
    z = int.from_bytes(proof[99:131], "little")
    h = int.from_bytes(hash256(preimage), "big") % ORDER
    public_key, ciphertext, token = affine(key), affine(cipher), affine(proof[:33])
    first = affine(proof[33:66])
    pieces = (packet(public_key, first, e, z, h),
              packet(ciphertext, multiply(z, ciphertext), z, 0, h),
              packet(token, multiply(e, token), e, 0, h))
    return push(preimage) + push(proof) + b"".join(map(push, pieces))


def run(cli, planner, workspace):
    anchor = source("public reveal transcript fixture", 6000, b"\x51")
    vector = run_plan(planner.resolve(), {
        "fund_txid": anchor.txid(), "reveal_vectors": True,
        "payout_scripts": [p2pkh(test_key(10 + seat)).hex() for seat in range(SEATS)],
    })
    sample, independent, wrong_slot = vector["samples"]
    params = bindings(vector, sample)
    workspace.mkdir(parents=True, exist_ok=True)
    package = workspace / "client"
    with TemporaryDirectory(dir=workspace) as temporary:
        build = Path(temporary) / "client"
        compile_result = subprocess.run(
            [cli, "build", str(PROJECT / "forth/reveal-checksig-action.fth"), "--kind", "wasm", "--output", str(build)],
            capture_output=True, text=True)
        assert compile_result.returncode == 0, (compile_result.stdout, compile_result.stderr)
        shutil.copytree(build, package, dirs_exist_ok=True)
    lock = compile_forth(cli, PROJECT / "forth/reveal-checksig-deferred.fth", "reveal-native-dleq-lock",
                         params, optimize=True)
    (workspace / "proof-lock.bsv").write_bytes(lock)

    # Load the completed artifacts before creating any transactions.
    client = RevealClient(package)
    lock = (workspace / "proof-lock.bsv").read_bytes()
    ops = list(script_operations(lock))
    code = b"".join(ops[ops.index(b"\xab") + 1:])
    seed = source("CHECKSIG WASM proof source", 7000, b"\x51")
    parent = Transaction((Input(seed.txid_wire(), 0),), (Output(100, b"\x51"), Output(6500, lock)))
    receipt = Receipt(cli)
    receipt.check("fund-artifact", parent, [(seed, 1000)], 1001)
    times = []
    previous_unlock = None
    for i, (share_sample, payout_script) in enumerate(
        ((sample, b"\x51"), (independent, p2pkh(test_key(11))), (sample, b"\x61" * 299 + b"\x51"))
    ):
        proof = witness(share_sample["shares"][0])
        incoming = Input(parent.txid_wire(), 1, sequence=0xfffffffc - i)
        payout = Output(6000 - i, payout_script)
        unsigned = Transaction((incoming,), (payout,), version=2, locktime=10 + i)
        spend_request = (incoming.outpoint() + struct.pack("<QQIIII", parent.outputs[1].value, payout.value,
                         incoming.sequence, unsigned.locktime, len(code), len(payout.script))
                         + statement(params) + proof[:131] + code + payout.script)
        start = perf_counter()
        raw = client.call("reveal-spend", spend_request)
        times.append((perf_counter() - start) * 1000)
        assert raw, "WASM rejected the valid proof spend"
        preimage = preimage_all(unsigned, 0, parent.outputs[1].value, code)
        unlock = client.call("reveal-witness", statement(params) + proof[:131] + preimage)
        assert unlock == reference_unlock(params, proof, preimage), "WASM auxiliary packet differs from reference"
        assert raw == unsigned.with_script(0, unlock).serialize(), "WASM transaction differs from reference"
        receipt.check(f"wasm-spend-{i}", Transaction.parse(raw), [(parent, 1001)], 1002)
        if previous_unlock is not None:
            receipt.check(f"stale-witness-{i}", unsigned.with_script(0, previous_unlock), [(parent, 1001)],
                          1002, expected="rejected", diagnostic="Error evaluating the script `OP_CHECKSIGVERIFY failed`")
        previous_unlock = unlock

    blob = witness(sample["shares"][0])
    public = statement(params)
    invalid = (
        ("wrong-slot", public, witness(wrong_slot["shares"][0])),
        ("noncanonical-field", public, FIELD.to_bytes(32, "little") + blob[32:]),
        ("noncanonical-scalar", public, blob[:99] + ORDER.to_bytes(32, "little") + blob[131:]),
        ("invalid-compression", public, blob[:32] + b"\x40" + blob[33:]),
        ("mismatched-key-sign", public[:64] + bytes([public[64] ^ 128]) + public[65:], blob),
    )
    for name, public_statement, proof in invalid:
        assert not client.call("reveal-witness", public_statement + proof[:131] + preimage), name
    witness_request = public + blob[:131] + preimage
    for request, capacity, overlap in ((b"", 12000, False), (witness_request, 10, False),
                                      (witness_request, 12000, True),
                                      (witness_request[:-4] + b"\x42\0\0\0", 12000, False)):
        assert not client.call("reveal-witness", request, capacity, overlap=overlap)
    assert not client.call("reveal-spend", spend_request[:68])

    print(json.dumps({"wasm_bytes": len(client.code), "wasm_sha256": sha256(client.code).hexdigest(),
                      "lock_bytes": len(lock), "lock_sha256": sha256(lock).hexdigest(),
                      "witness_bytes": len(unlock), "transaction_bytes": len(raw),
                      "wasm_build_ms": times, "validation_ms": receipt.times_ms,
                      "cases": {name: case["status"] for name, case in receipt.cases.items()},
                      "wasm_rejections": len(invalid) + 5}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    run(args.cli, args.planner, args.workspace)
