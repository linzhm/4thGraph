"""Build a separate pinned gnark test binary against the lab's existing signed Forth relation."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
FLAT = HERE.parents[1] / "flat"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["mint", "join", "all", "next", "next-size", "layout", "verify", "build-verifier", "vk-json", "digest"])
    parser.add_argument("--packets", type=Path, help="current-only packets from flat/run_bn_history.py --prepare-only")
    parser.add_argument("--out", type=Path, help="local experimental keys, proofs and reports")
    parser.add_argument("--go", default="go")
    parser.add_argument("--mint-vk-pin", default="", help="independently approved mint VK required for a separate join")
    parser.add_argument("--parent-vk", type=Path, help="approved native BLS381 merge VK (next-size may use an explicitly labeled arity-matched key)")
    parser.add_argument("--parent-vk-pin", default="", help="trusted SHA256 pin of --parent-vk")
    parser.add_argument("--parent-proof", type=Path, help="actual previous merge's detached gnark proof, required by next")
    parser.add_argument("--export-dir", type=Path, help="optional scratch directory for native R1CS and private proving witness")
    parser.add_argument("--r1cs", type=Path, help="exported native R1CS for layout")
    parser.add_argument("--payment-request", type=Path, help="independent receiver claim file for verify")
    parser.add_argument("--payment-stage", choices=["merge", "next"], help="expected transfer type for verify")
    parser.add_argument("--issue-local-test-next", action="store_true", help="after authenticating the actual merge, generate ephemeral circuit-specific next parameters and a native test proof")
    parser.add_argument("--vk-input", type=Path, help="public native VK binary or canonical affine VK JSON")
    parser.add_argument("--vk-output", type=Path, help="converted public VK")
    parser.add_argument("--restore", action="store_true", help="restore canonical binary VK from JSON into a temporary path")
    args = parser.parse_args()
    if args.issue_local_test_next and args.action != "next":
        parser.error("--issue-local-test-next is only available for next with its authenticated merge receipt")
    if args.action not in {"layout", "next-size", "verify", "build-verifier", "vk-json", "digest"} and not args.packets:
        parser.error("this action requires signed transaction packets")
    if args.action not in {"verify", "vk-json", "digest"} and not args.out:
        parser.error("this action needs --out")
    out = args.out.resolve() if args.out else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "P23_PACKETS": str(args.packets.resolve()) if args.packets else "", "P23_OUT": str(out), "P23_MINT_PIN": args.mint_vk_pin}
    if args.export_dir:
        env["P23_EXPORT"] = str(args.export_dir.resolve())
    with tempfile.TemporaryDirectory(prefix="p23-native-") as tmp:
        tmp = Path(tmp)
        for f in (*FLAT.glob("*.go"), FLAT / "go.mod", FLAT / "go.sum"):
            if not f.name.endswith("_test.go"):
                (tmp / f.name).symlink_to(f)
        for f in HERE.glob("*_test.go"):
            shutil.copy2(f, tmp / f.name)
        if args.action == "digest":
            if not args.payment_request or not args.payment_stage:
                parser.error("digest requires the independent --payment-request and --payment-stage")
            env.update(P23_PAYMENT_REQUEST=str(args.payment_request.resolve()), P23_PAYMENT_STAGE=args.payment_stage)
            subprocess.run([args.go, "test", "-buildvcs=false", "-mod=readonly", "-count=1", "-timeout=0", "-run=^TestP23RequestedDigest$", "-v", "."], env=env, cwd=tmp, check=True)
            return
        if args.action == "vk-json":
            if not args.vk_input or not args.vk_output or len(args.parent_vk_pin)!=64:
                parser.error("vk-json requires --vk-input, --vk-output and the independent --parent-vk-pin")
            env.update(P23_VK_SOURCE=str(args.vk_input.resolve()), P23_VK_DEST=str(args.vk_output.resolve()),
                       P23_VK_RESTORE="1" if args.restore else "0", P23_MERGE_PIN=args.parent_vk_pin)
            subprocess.run([args.go, "test", "-buildvcs=false", "-mod=readonly", "-count=1", "-timeout=0", "-run=^TestP23VKCodec$", "-v", "."], env=env, cwd=tmp, check=True)
            return
        if args.action == "build-verifier":
            subprocess.run([args.go, "test", "-c", "-buildvcs=false", "-mod=readonly", "-o", str(out / "p23-verifier"), "."], env=env, cwd=tmp, check=True)
            return
        if args.action == "layout":
            if not args.r1cs:
                parser.error("layout needs --r1cs")
            env["P23_R1CS"] = str(args.r1cs.resolve())
            subprocess.run([args.go, "test", "-buildvcs=false", "-mod=readonly", "-count=1", "-timeout=0", "-run=^TestP23Layout$", "-v", "."], env=env, cwd=tmp, check=True)
            return
        if args.action in {"next", "next-size", "verify"}:
            if not args.parent_vk or len(args.parent_vk_pin) != 64 or (args.action != "next-size" and not args.parent_proof):
                parser.error("next requires --parent-vk, --parent-vk-pin and --parent-proof; next-size needs the VK and pin")
            env.update(P23_MERGE_VK=str(args.parent_vk.resolve()), P23_MERGE_PIN=args.parent_vk_pin,
                       P23_NEXT_SIZE_ONLY="1" if args.action == "next-size" else "0")
            if args.parent_proof:
                env["P23_MERGE_PROOF"] = str(args.parent_proof.resolve())
            if args.issue_local_test_next:
                env["P23_ISSUE_TEST_NEXT"] = "1"
            action_test = "TestP23Next"
            if args.action == "verify":
                if not args.payment_request or not args.payment_stage:
                    parser.error("verify requires the independent --payment-request and --payment-stage")
                action_test = "TestP23Receive"
                env.update(P23_PAYMENT_REQUEST=str(args.payment_request.resolve()), P23_PAYMENT_STAGE=args.payment_stage)
            subprocess.run([args.go, "test", "-buildvcs=false", "-mod=readonly", "-count=1", "-timeout=0", f"-run=^{action_test}$", "-v", "."], env=env, cwd=tmp, check=True)
            return
        if args.action != "join":
            subprocess.run([args.go, "test", "-buildvcs=false", "-mod=readonly", "-count=1", "-timeout=0", "-run=^TestP23Mints$", "-v", "."], env=env, cwd=tmp, check=True)
        if args.action == "all":
            import hashlib
            env["P23_MINT_PIN"] = hashlib.sha256((out / "mint.vk").read_bytes()).hexdigest()
        if args.action != "mint":
            if len(env["P23_MINT_PIN"]) != 64:
                raise ValueError("supply the independently approved mint VK pin")
            subprocess.run([args.go, "test", "-buildvcs=false", "-mod=readonly", "-count=1", "-timeout=0", "-run=^TestP23Join$", "-v", "."], env=env, cwd=tmp, check=True)


if __name__ == "__main__":
    main()
