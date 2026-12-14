"""Compare preparation on the archived batch. No native proof verifier is installed."""
import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from build_direct_fixed import build_package, PROJECT
import claim_stark
import claim_groth16
import claim_plonk
from claim_lineage import BASE, load_deploy
from claim_v11_fixture import ARCHIVE, read
from namespace_project.direct_fixed_lease_wasm import project_contract


def rebuild(groups):
    with TemporaryDirectory() as tmp:
        out = Path(tmp) / "package"
        result = build_package(PROJECT.parents[1], out, name="namespace-direct-lease",
                               contract="direct-lease", deploy=load_deploy(BASE/"cases.named-five-v10.json"),
                               extra_modules=("direct_fixed_lease.py",), batch_fixture=True)
        digest = result["package"]["sha256"]
        if digest != "2a6853984613ea953765f9dfed42021a12ad83689fab1263c4c0f888a92fc95d":
            raise ValueError("unapproved fixture package build")
        host = project_contract.ProjectContract(out/"manifest.json", digest)
        package = host.package
        if package["profile"] != "yns-batch-claim-v11":
            raise ValueError("unexpected project profile")
        for name in ("base", "transfer", "claim"):
            lock = groups[name][-1].outputs[0].script
            params = {p["name"]:lock[p["offset"]:p["offset"]+p["length"]].hex()
                      for p in package["parameters"]}
            if host.build_script_pubkey("yns-batch-claim-v11@1", params) != lock:
                raise ValueError("WASM differs from archived "+name)
        return dict(package_sha256=digest, revision=result["fourthgraph_revision"],
                    template="yns-batch-claim-v11@1", reproduced=["settle","transfer","claim"])


ROUTES = {"stark":claim_stark, "groth16":claim_groth16, "plonk":claim_plonk}


def profile_hash(route):
    return sha256(json.dumps(route.PROFILE, sort_keys=True, separators=(",",":")).encode()).hexdigest()


def prepare(name, public, expected):
    route = ROUTES[name]
    if profile_hash(route) != PINS[name] or public != expected or len(public) != 191:
        raise ValueError("different proof profile or public statement")
    values = route.inputs(public)
    if route.decode(values) != expected:
        raise ValueError("lossy encoding")
    report = dict(profile=route.PROFILE, profile_sha256=PINS[name],
                  public_values=list(map(str, values)), native_verified=False,
                  proof_bytes=None, native_lock_bytes=None, native_unlock_bytes=None,
                  native_tx_bytes=None, proving_seconds=None, peak_memory_bytes=None,
                  node_policy="untested")
    if name == "plonk":
        report["srs_capacity"] = claim_plonk.capacity(None, None)
    return report


def controls(public, claim):
    """Common byte-level controls. No new signatures and no native acceptance claim."""
    cases = {}
    for field, offset in (("root",8), ("domain",44), ("name",77), ("round",83), ("endpoint",115),
                          ("state",151), ("first_term",183), ("term",187)):
        altered = public[:offset] + bytes([public[offset]^1]) + public[offset+1:]
        cases[field] = sha256(altered).hexdigest()
    a, b, c, d = claim.inputs
    nft, payout = claim.outputs
    for label, changed in {
        "short_199":replace(claim, outputs=(nft, replace(payout, value=199))),
        "reorder":replace(claim, inputs=(a,c,b,d)),
        "duplicate":replace(claim, inputs=(a,b,b,d)),
        "wrong_slot":replace(claim, inputs=(replace(a,vout=1),b,c,d)),
        "extra_successor":replace(claim, outputs=(nft,payout,nft)),
    }.items():
        cases[label] = changed.txid()
    return cases


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["compare","verify"])
    parser.add_argument("--route", choices=ROUTES)
    parser.add_argument("--wasm", action="store_true", help="rebuild and compare the pinned v11 Lease template")
    args = parser.parse_args(argv)
    if args.action == "verify" and not args.route:
        parser.error("verify requires --route")
    groups, base, public = read(ARCHIVE)
    claim, = groups["claim"]
    lease = groups["transfer"][0].outputs[0]
    share = groups["child"][3].outputs[7]
    deposit = groups["deposit"][0].outputs[0]
    sponsor = groups["funding"][-1].outputs[0]
    pins = json.loads((ARCHIVE.parent/"claim-abi.json").read_bytes())["v11"]
    baseline = dict(control_ids=controls(public, claim), statement_hex=public.hex(), statement_sha256=sha256(public).hexdigest(),
                    base_sha256=sha256(base).hexdigest(), base_proof="missing",
                    inputs=[i.outpoint().hex() for i in claim.inputs],
                    inputs_sats=[o.value for o in (lease, share, deposit, sponsor)],
                    outputs_sats=[o.value for o in claim.outputs], claim=claim.txid(),
                    input_lock_bytes=[len(o.script) for o in (lease,share,deposit,sponsor)],
                    unlock_bytes=[len(i.script) for i in claim.inputs], tx_bytes=len(claim.serialize()),
                    successor_unchanged=lease == claim.outputs[0])
    if args.wasm:
        baseline["constructor"] = rebuild(groups)
    routes = [args.route] if args.route else ROUTES
    result = {name:prepare(name, public, bytes.fromhex(pins["public_hex"])) for name in routes}
    print(json.dumps(dict(baseline=baseline, routes=result, status="native_verifier_unavailable"), sort_keys=True))
    return 3 if args.action == "verify" else 0


PINS = {'stark': '32594917ddd93a06b056a5c25daa469caa9ac482e082f6159935b5a4710c950f', 'groth16': '180dd7798b3e9ed1b7aacf6ed91bc73af8d4f8d09285bd8fe70f6e86d2267200', 'plonk': '6b1be2738a24127d975c60f60bac34f1707987530c898a8f09d837ecee320326'}
