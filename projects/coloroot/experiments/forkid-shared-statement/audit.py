"""Generate or replay two positive, unsigned ForkID statement fixtures."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from fourthgraph.bsv.transaction import (
    FORKID, SIGHASH_ALL, Input, Output, Transaction, hash256, preimage_forkid,
)


ROOT = Path(__file__).resolve().parent
RUNAR_REVISION = "dbcc4269f8e0895c4738cf86948b05b7d62a2010"


def inspect_original(raw, vout, expected_outputs):
    """Compare both ForkID views against the canonical ordered wire fields."""
    tx = Transaction.parse(raw)
    outputs = tuple(output.serialize() for output in tx.outputs)
    if outputs != expected_outputs or not 0 <= vout < len(outputs):
        raise ValueError("unexpected ordered TxOuts or receive output index")
    frame = (
        tx.version.to_bytes(4, "little")
        + hash256(b"".join(item.outpoint() for item in tx.inputs))
        + hash256(b"".join(item.sequence.to_bytes(4, "little") for item in tx.inputs))
        + hash256(b"".join(outputs))
        + tx.locktime.to_bytes(4, "little")
    )
    for index in range(len(tx.inputs)):
        # Only shared fields are used. The input-local scriptCode and amount are
        # neutral placeholders because these synthetic prevouts are never spent.
        preimage = preimage_forkid(tx, index, 0, b"", FORKID | SIGHASH_ALL)
        if preimage[:68] + preimage[-40:-4] != frame:
            raise ValueError("ForkID shared fields differ from the ordered wire fields")
    return {
        "raw_hex": raw.hex(),
        "fixture_txid": hash256(raw)[::-1].hex(),
        "receive_vout": vout,
        "receive_txout_hex": outputs[vout].hex(),
        "ordered_txouts_hex": [item.hex() for item in outputs],
        "frame_hex": frame.hex(),
        "frame_sha256": sha256(frame).hexdigest(),
    }


def fixture_cases():
    inputs = (
        Input(hash256(b"Coloroot statement test-only parent A"), 0, sequence=0xfffffffe),
        Input(hash256(b"Coloroot statement test-only parent B"), 1, sequence=0xfffffffd),
    )
    receiver = Output(6000, b"\x6a\x04recv")
    other = Output(4000, b"\x6a\x04else")
    cases = {}
    for name, outputs, vout in (
        ("receive_first", (receiver, other), 0),
        ("receive_last", (other, receiver), 1),
    ):
        expected_outputs = tuple(output.serialize() for output in outputs)
        cases[name] = inspect_original(Transaction(inputs, outputs).serialize(), vout, expected_outputs)
    first = cases["receive_first"]
    raw = bytes.fromhex(first["raw_hex"])
    wire_with_push = Transaction.parse(raw).with_script(0, bytes.fromhex("012a")).serialize()
    ordered = tuple(bytes.fromhex(item) for item in first["ordered_txouts_hex"])
    updated = inspect_original(wire_with_push, first["receive_vout"], ordered)
    if updated["frame_hex"] != first["frame_hex"] or updated["fixture_txid"] == first["fixture_txid"]:
        raise ValueError("inert unlock bytes must change txid but preserve the ForkID frame")
    return cases, {"original_txid": first["fixture_txid"], "with_inert_push_txid": updated["fixture_txid"],
                   "unchanged_frame_sha256": updated["frame_sha256"]}


def invoke(command, *, cwd, env, input_data=None):
    result = subprocess.run(command, cwd=cwd, env=env, input=input_data, text=True,
                            capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(result.stderr or result.stdout)
    return result.stdout


def audit(runar, go, archived):
    runar = runar.resolve()
    revision = subprocess.check_output(["git", "-C", str(runar), "rev-parse", "HEAD"], text=True).strip()
    tracked = subprocess.check_output(["git", "-C", str(runar), "status", "--porcelain", "-uno"], text=True)
    if revision != RUNAR_REVISION or tracked:
        raise ValueError(f"expected clean Rúnar {RUNAR_REVISION}")
    cases, wire_only = fixture_cases()
    request = {"frames": [case["frame_hex"] for case in cases.values()]}
    if archived is not None:
        request["proof_archive"] = archived["proof_archive"]
        for name, case in cases.items():
            old = archived["cases"][name]
            if any(old[field] != value for field, value in case.items()):
                raise ValueError(f"{name}: archived wire fixture differs from current source")

    with TemporaryDirectory(prefix="forkid-statement-") as tmp:
        env = {**os.environ, "GOTOOLCHAIN": "local", "GOPROXY": "off"}
        modules = [str(path) for path in (ROOT, runar / "compilers/go", runar / "packages/runar-go")]
        invoke([go, "work", "init", *modules], cwd=tmp, env=env)
        env["GOWORK"] = str(Path(tmp) / "go.work")
        # runar-go references this compiler tag, which is local to the pinned
        # workspace. Resolve that version explicitly when gnark adds a third root.
        compiler = "github.com/icellan/runar/compilers/go@v1.0.0-rc.1"
        invoke([go, "work", "edit", "-replace", f"{compiler}={modules[1]}"], cwd=tmp, env=env)
        result = json.loads(invoke([go, "run", "."], cwd=ROOT, env=env, input_data=json.dumps(request)))
    checks = result.pop("cases")
    for case, check in zip(cases.values(), checks, strict=True):
        case.update(check)
    report = {**result, "runar_revision": revision, "cases": cases, "unlock_bytes_transport_check": wire_only,
              "consensus_transaction_authentication": "not_run", "recursive_continuation": "not_run"}
    if archived is not None:
        for field in ("vk_sha256", "script_sha256", "script_bytes", "cases", "unlock_bytes_transport_check"):
            if report[field] != archived[field]:
                raise ValueError(f"replay differs from archived {field}")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runar", type=Path, required=True)
    parser.add_argument("--go", default="go", help="absolute path or command for a Go with populated module cache")
    parser.add_argument("--replay", type=Path, help="verify the stored public fixture VK and proofs")
    args = parser.parse_args()
    archive = json.loads(args.replay.read_text()) if args.replay else None
    print(json.dumps(audit(args.runar, args.go, archive), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
