"""Check two public BN254 proofs and the public fixed-statement Forth policy."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from fourthgraph._paths import CHECKOUT
from fourthgraph.compiler.source import SourceCompiler, expanded
from fourthgraph.verification.circuit_tools import SNARKJS_PACKAGE
from fourthgraph.verification.groth16_bn254 import (
    BN254_ENTRY, BN254_TYPES, BN254_WORDS, RUNAR_REVISION,
    ForthVerifier, build_adapter, checked, public_signals,
)


PUBLIC_PROJECT = CHECKOUT / "projects/groth16-bn254"
FIXTURE = PUBLIC_PROJECT / "versions/v0.1.0/fixture.json"
SOURCE = PUBLIC_PROJECT / "forth/optimized-verifier.fth"
RELEASE = PUBLIC_PROJECT / "versions/v0.7.0/measurements.json"
CASES = ("wrap", "other")


def canonical(document):
    return json.dumps(document, sort_keys=True, separators=(",", ":")).encode()


def binding_stage(source):
    frontend = SourceCompiler(source.decode("utf-8"), vocabulary=BN254_WORDS, stack_types=BN254_TYPES,
                              backend="groth16-bn254", source_path=SOURCE)
    fixed = BN254_WORDS["bn254-fixed-public-inputs"]
    stages = [word for word, _ in expanded(frontend.words[BN254_ENTRY].body) if word is fixed]
    if stages != [fixed] or not fixed.build_only:
        raise ValueError("the Forth entry no longer has the expected fixed-statement build stage")
    return fixed


def host_command(package):
    if package is None:
        return ["npx", "--offline", "--yes", f"--package={SNARKJS_PACKAGE}", "snarkjs"]
    package = package.resolve()
    metadata = json.loads((package / "package.json").read_bytes())
    if f"{metadata['name']}@{metadata['version']}" != SNARKJS_PACKAGE:
        raise ValueError(f"host verification requires {SNARKJS_PACKAGE}")
    return ["node", str(package / metadata["bin"]["snarkjs"])]


def audit(runar, go, snarkjs):
    fixture_raw, source = FIXTURE.read_bytes(), SOURCE.read_bytes()
    fixture = json.loads(fixture_raw)
    release = json.loads(RELEASE.read_bytes())
    if (sha256(fixture_raw).hexdigest() != release["fixture_sha256"]
            or sha256(source).hexdigest() != release["source_sha256"]
            or release["runar_revision"] != RUNAR_REVISION):
        raise ValueError("the public fixture, policy or Rúnar pin does not match v0.7.0")
    bind = binding_stage(source)
    vk = canonical(fixture["verification_key"])
    inputs = {case: public_signals(canonical(fixture[case]["public"])) for case in CASES}
    if inputs["wrap"] == inputs["other"]:
        raise ValueError("expected two distinct public statements")

    verifier_command = host_command(snarkjs)
    build = "not_run"
    results = {}
    with TemporaryDirectory(prefix="coloroot-bn254-varying-statement-") as tmp:
        work = Path(tmp)
        (work / "vk.json").write_bytes(vk)
        if runar is not None:
            build_adapter(runar, work / "adapter", go=go)
            verifier = ForthVerifier(work / "adapter", vk, work, source, source_path=SOURCE)
            owner = bytes.fromhex(fixture["owner_public_key"])
        locks = {}
        for case, signals in inputs.items():
            (work / "public.json").write_bytes(canonical(signals))
            (work / "proof.json").write_bytes(canonical(fixture[case]["proof"]))
            stdout = checked([*verifier_command, "groth16", "verify",
                              "vk.json", "public.json", "proof.json"], cwd=work)
            if "OK!" not in stdout:
                raise ValueError(f"the host verifier did not accept {case}")
            pinned, = bind.run(None, signals, None)
            archived = release["funded_replays"][case]
            row = {"public_inputs": signals, "host_verification": "passed",
                   "compile_time_public_inputs": pinned, "archived_lock_sha256": archived["script_sha256"]}
            if runar is not None:
                locks[case] = verifier.compile(signals, owner)
                row["rebuilt_lock_sha256"] = sha256(locks[case]).hexdigest()
                row["rebuilt_lock_bytes"] = len(locks[case])
                row["matches_archived_lock"] = row["rebuilt_lock_sha256"] == row["archived_lock_sha256"]
            results[case] = row
        if runar is not None:
            if locks["wrap"] == locks["other"]:
                raise ValueError("the two fixed-statement compilations unexpectedly emitted identical locks")
            build = "distinct_fixed_locks"

    if results["wrap"]["archived_lock_sha256"] == results["other"]["archived_lock_sha256"]:
        raise ValueError("expected distinct archived fixed-statement locks")
    return {
        "fixture_sha256": release["fixture_sha256"], "verification_key_sha256": sha256(vk).hexdigest(),
        "forth_source_sha256": release["source_sha256"], "runar_revision": RUNAR_REVISION,
        "host_verifier": SNARKJS_PACKAGE, "build": build, "cases": results,
        "same_lock_gate": "blocked_fixed_public_inputs", "same_lock_script_execution": "not_run",
        "seal_only_continuation": "not_run", "performance": "not_measured",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runar", type=Path, help="optionally recompile using the clean pinned checkout")
    parser.add_argument("--go", default="go", help="Go binary used for compilation")
    parser.add_argument("--snarkjs", type=Path, help="directory of an installed pinned snarkjs package")
    args = parser.parse_args()
    print(json.dumps(audit(args.runar, args.go, args.snarkjs), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
