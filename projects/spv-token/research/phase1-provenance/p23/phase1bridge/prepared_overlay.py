"""Build a diagnostic overlay on the exact gnark v0.16.5 Phase2.Initialize.

Stock code always recomputes four group FFTs. This disposable overlay adds a
table injection seam and exposes those same private FFT routines for comparison.
"""
import argparse
import hashlib
import shutil
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


def run(go, ptau, digest, power, binary):
    module = "github.com/consensys/gnark"
    version = subprocess.check_output([go, "list", "-m", "-f", "{{.Version}}", module], text=True).strip()
    if version != "v0.16.5":
        raise ValueError(f"unsupported gnark {version}")
    root = Path(subprocess.check_output([go, "list", "-m", "-f", "{{.Dir}}", module], text=True).strip())
    original = root / "backend/groth16/bls12-381/mpcsetup/phase2.go"
    if hashlib.sha256(original.read_bytes()).hexdigest() != "6bbfee846924eafac506fb0d1073ae286b5221110895293c317ffbd1ff8f5fb2":
        raise ValueError("pinned gnark phase2.go differs")
    source = original.read_text()
    begin = source.index("\tcoeffTau1 := lagrangeCoeffsG1(commons.G1.Tau, n)")
    end = source.index("\n\tnbInternal, nbSecret, nbPublic", begin)
    normal = source[begin:end]
    for name in ["coeffTau1", "coeffTau2", "coeffAlphaTau1", "coeffBetaTau1"]:
        assert normal.count(name + " :=") == 1
        normal = normal.replace(name + " :=", name + " =")
    patched = (source[:begin] + """
    var coeffTau1, coeffAlphaTau1, coeffBetaTau1 []curve.G1Affine
    var coeffTau2 []curve.G2Affine
    if BridgeDiagnosticTables != nil {
        coeffTau1, coeffTau2, coeffAlphaTau1, coeffBetaTau1 = BridgeDiagnosticTables(commons,n)
    } else {
""" + normal + "}\n" + source[end:] + """
var BridgeDiagnosticTables func(*SrsCommons,int)([]curve.G1Affine,[]curve.G2Affine,[]curve.G1Affine,[]curve.G1Affine)
func BridgeReference(c *SrsCommons,n int)([]curve.G1Affine,[]curve.G2Affine,[]curve.G1Affine,[]curve.G1Affine){
  return lagrangeCoeffsG1(c.G1.Tau,n),lagrangeCoeffsG2(c.G2.Tau,n),lagrangeCoeffsG1(c.G1.AlphaTau,n),lagrangeCoeffsG1(c.G1.BetaTau,n)
}
""")
    with TemporaryDirectory() as work:
        tmp = Path(work)
        copy = tmp / "gnark"
        shutil.copytree(root,copy)
        for folder, _, _ in os.walk(copy):
            Path(folder).chmod(0o700)
        replacement=copy/original.relative_to(root)
        replacement.chmod(0o600)
        replacement.write_text(patched)
        mod=tmp/"scratch.mod"
        shutil.copyfile("go.mod",mod)
        shutil.copyfile("go.sum",tmp/"scratch.sum")
        subprocess.run([go,"mod","edit",f"-modfile={mod}",f"-replace={module}={copy}"],check=True)
        if binary:
            subprocess.run([go,"build",f"-modfile={mod}","-mod=readonly","-buildvcs=false",
                            "-tags=preparedprobe","-o",str(Path(binary).resolve()),"./cmd/prove"],check=True)
            return
        subprocess.run([go,"run",f"-modfile={mod}","-mod=readonly","-buildvcs=false","-tags=preparedprobe",
                        "./cmd/prepared","-ptau",ptau,"-sha256",digest,"-power",str(power)],check=True)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--go",default="go")
    parser.add_argument("--build-prover",metavar="BINARY",help="build the pinned-R1CS setup/prove/verify entry instead")
    parser.add_argument("--ptau")
    parser.add_argument("--sha256")
    parser.add_argument("--power",type=int)
    args=parser.parse_args()
    if not args.build_prover and None in (args.ptau,args.sha256,args.power):
        parser.error("supply --ptau, --sha256 and --power or --build-prover")
    run(args.go,args.ptau,args.sha256,args.power,args.build_prover)
