"""Compile the fixed BLS12-381 payment relation or build its witness from signed wire data."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import resource
import subprocess
import time

HERE = Path(__file__).resolve().parent
REVISION = "7112c52ccdc38f6530b02f66cdb0e220a50e0c37"
NAMES = ("anchor", "mint_a", "mint_b", "merge")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def compile_circuit(args):
    lib = args.deps.resolve()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if (out / "main.r1cs").exists():
        raise ValueError("choose an output directory without an existing main.r1cs")
    sha_lib = out / "sha-148"
    sha_lib.mkdir(exist_ok=True)
    for name in ("mimo_relation.circom", "sha256_bytes.circom"):
        source = f"projects/groth16/circuits/{name}"
        checked = subprocess.check_output(["git", "-C", HERE, "show", f"{REVISION}:{source}"])
        (sha_lib / name).write_bytes(checked)
    version = subprocess.check_output([args.circom, "--version"], text=True).strip()
    if version != "circom compiler 2.2.3":
        raise ValueError("requires pinned Circom 2.2.3")
    if not (lib / "circom-ecdsa/circuits/ecdsa.circom").is_file():
        raise ValueError("prepare pinned sources with owner_deps.sh")
    snapshot = out / "sources"
    snapshot.mkdir(exist_ok=True)
    for name in ("main.circom", "policy.circom", "owner.circom"):
        (snapshot / name).write_bytes((HERE / name).read_bytes())
    command = [str(args.circom), "--prime", "bls12381", "--O1", "--r1cs", "--wasm", "-l", str(sha_lib),
               "-l", str(lib), "-o", str(out), str(snapshot / "main.circom")]
    start = time.perf_counter()
    log = out / "circom.log"
    guard = None
    with log.open("w") as stream:
        process = subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT)
        try:
            while process.poll() is None:
                if args.reserve_mib:
                    cg = Path("/sys/fs/cgroup")
                    stats = dict(line.split() for line in (cg / "memory.stat").read_text().splitlines())
                    hard = int((cg / "memory.max").read_text())
                    # Reclaimable file cache includes streamed R1CS pages.
                    available = hard - int(stats["anon"]) - int(stats["kernel"])
                    if available < args.reserve_mib * 1024**2:
                        guard = f"guard stopped compiler with {available} bytes above cgroup anon + kernel"
                        process.terminate()
                        break
                time.sleep(0.25)
        finally:
            if process.poll() is None and guard is None:
                process.terminate()
            code = process.wait()
    elapsed = time.perf_counter() - start
    console = re.sub(r"\x1b\[[;0-9]*m", "", log.read_text())
    print("\n".join(console.splitlines()[-12:]))
    r1cs = out / "main.r1cs"
    report = {"compiler": version, "prime": "bls12381", "optimization": "O1", "returncode": code, "memory_guard": guard,
              "wall_s": elapsed, "peak_rss_kib": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
              "sha_archive_revision": REVISION,
              "ecdsa_upstream_commit": subprocess.check_output(["git", "-C", lib / "circom-ecdsa", "rev-parse", "HEAD"],text=True).strip(),
              "circomlib_tarball_sha256": digest(lib / "circomlib-2.0.2.tgz"),
              "compiler_warnings": dict(Counter(re.findall(r"warning\[([A-Z0-9]+)\]", console))),
              "sources_sha256": {p.name:digest(p) for p in [*sorted(snapshot.glob("*.circom")), *sorted(sha_lib.glob("*.circom"))]}}
    if "Written successfully:" in console and r1cs.is_file():
        for name in ("non-linear constraints","linear constraints","public inputs","private inputs","public outputs","wires","labels"):
            report[name] = int(re.search(r"^" + name + r": (\d+)", console, re.M).group(1))
        report["rows"] = report["non-linear constraints"] + report["linear constraints"]
        report["domain_log2"] = (report["rows"] + report["public inputs"] + report["public outputs"]).bit_length()
        report["fits_p23"] = report["domain_log2"] <= 23
        report.update(r1cs_bytes=r1cs.stat().st_size, r1cs_sha256=digest(r1cs))
    (out / "compile.json").write_text(json.dumps(report,indent=2)+"\n")
    if code:
        raise SystemExit(f"Circom exit {code}. See {log}")


def public_fields(payments, name):
    def unique(pairs):
        out = dict(pairs)
        if len(out) != len(pairs):
            raise ValueError("duplicate payment field")
        return out
    request = json.loads(payments.read_bytes(),object_pairs_hook=unique)[name]
    bounds = {"vout": (0,1), "satoshis": (0,2_100_000_000_000_000),
              "amount": (1,2**64-1), "revision": (0,2**32-1)}
    widths = {"anchor":32,"txid":32,"asset":32,"owner":33}
    if set(request) != {"stage", *bounds, *widths} or request["stage"] != "merge":
        raise ValueError("expected complete merge payment request")
    data = {}
    for k,(lo,hi) in bounds.items():
        n = request[k]
        if type(n) is not int or not lo <= n <= hi:
            raise ValueError(f"invalid payment integer {k}")
        data[k] = n
    for k,w in widths.items():
        item = request[k]
        if type(item) is not str or re.fullmatch(rf"[a-f0-9]{{{w*2}}}",item) is None:
            raise ValueError(f"invalid payment byte field {k}")
        b = bytes.fromhex(item)
        if k == "owner" and b[0] not in (2,3):
            raise ValueError("expected compressed owner key")
        data[k] = list(b[::-1] if k in ("anchor","txid") else b)
    return data


def check_payment(args):
    from check_witness import check, exact, field, sections, U32

    approved = public_fields(args.payments, args.name)
    ordered = []
    for key in ("anchor","asset","txid","vout","satoshis","amount","revision","owner"):
        value = approved[key]
        ordered.extend(value if isinstance(value,list) else [value])
    with args.wtns.open("rb") as w:
        data = sections(w, b"wtns", 2)
        w.seek(data[1][0])
        field(w)
        count = U32.unpack(exact(w, 4))[0]
        if count <= len(ordered) or data[2][1] != count*32:
            raise ValueError("wrong witness length")
        w.seek(data[2][0])
        if [int.from_bytes(exact(w,32), "little") for _ in range(1+len(ordered))] != [1,*ordered]:
            raise ValueError("independent payment request differs from the public witness")
    circuit_digest = digest(args.r1cs)
    if circuit_digest != args.r1cs_sha256:
        raise ValueError("unexpected R1CS fingerprint")
    result = check(args.r1cs, args.wtns)
    if result["public_inputs"] != len(ordered) or result["outputs"] != 0:
        raise ValueError("unexpected public ABI")
    result.update(payment=args.name, payment_public_wires=len(ordered), r1cs_sha256=circuit_digest,
                  witness_sha256=digest(args.wtns), mode="complete witness and R1CS diagnostic")
    print(json.dumps(result,indent=2))


def prepare_witness(args):
    from fourthgraph.bsv.transaction import Transaction
    from owner_inputs import ybytes

    packet = json.loads(args.packet.read_bytes())
    raw = ({n: bytes.fromhex(packet["stages"][n]["raw"]) for n in NAMES} if "stages" in packet
           else {n: bytes.fromhex(packet["transactions"][n]) for n in NAMES})
    if [len(b) for b in raw.values()] != [373,252,252,608]:
        raise ValueError("transaction serialization is outside this circuit profile")
    txs = {n:Transaction.parse(b) for n,b in raw.items()}
    by_id = {tx.txid_wire():tx for tx in txs.values()}
    sig_y = [ybytes(by_id[i.txid].outputs[i.vout].script[-34:-1]) for n in NAMES[1:] for i in txs[n].inputs]
    data = public_fields(args.payments, args.name)
    data.update(raw=list(b"".join(raw.values())), sigY=sig_y,
                outputY=[ybytes(out.script[-34:-1]) for out in txs["merge"].outputs])
    args.out.write_text(json.dumps(data,separators=(",", ":"))+"\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="mode",required=True)
    compiler = sub.add_parser("compile")
    compiler.add_argument("--circom", required=True)
    compiler.add_argument("--deps", required=True, type=Path)
    compiler.add_argument("--reserve-mib", type=int, default=0, help="optional cgroup v2 memory headroom")
    compiler.add_argument("--out", required=True, type=Path)
    wit = sub.add_parser("inputs")
    wit.add_argument("--packet", required=True, type=Path)
    wit.add_argument("--payments", required=True, type=Path, help="independently provisioned receiver requests")
    wit.add_argument("--name", required=True)
    wit.add_argument("--out", required=True, type=Path)
    chk = sub.add_parser("check", help="bind external payment then stream-check all constraints")
    chk.add_argument("--r1cs", required=True, type=Path)
    chk.add_argument("--r1cs-sha256", required=True, help="expected digest of the locally approved compiled relation")
    chk.add_argument("--wtns", required=True, type=Path)
    chk.add_argument("--payments", required=True, type=Path)
    chk.add_argument("--name", required=True)
    args = cli.parse_args()
    if args.mode == "compile":
        compile_circuit(args)
    elif args.mode == "inputs":
        prepare_witness(args)
    else:
        check_payment(args)
