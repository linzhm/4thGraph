"""Build the experimental direct auction project in the pinned 4thGraph packager."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from build import REVISION, PROJECT


def build_package(checkout, output, *, name, contract, extra_modules=(), deploy=None, batch_fixture=False):
    checkout = Path(checkout).resolve(strict=True)
    output = Path(output).resolve()
    with TemporaryDirectory(prefix="namespace-direct-bid-") as directory:
        clone = Path(directory) / "4thGraph"
        subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout", "--", str(checkout), str(clone)], check=True)
        subprocess.run(["git", "-C", str(clone), "checkout", "--quiet", "--detach", REVISION], check=True)
        project = clone / "projects" / name
        shutil.copytree(PROJECT / "forth", project / "forth")
        shutil.copytree(PROJECT / "contract" / contract, project / "contract")
        # Both direct packages compile the same fixture policy.
        shutil.copyfile(PROJECT / "contract" / "direct-fixed" / "cases.json",
                        project / "contract" / "cases.json")
        if deploy is not None:
            from namespace_project.direct_fixed_source import validate_deploy
            validate_deploy(deploy)
            (project / "contract/cases.json").write_text(json.dumps(deploy, sort_keys=True))
        if batch_fixture:
            if contract != "direct-lease" or not deploy or deploy.get("deploy_version") != 10:
                raise ValueError("expected isolated named Lease fixture")
            spec = project / "contract/project.json"
            spec.write_text(json.dumps(dict(json.loads(spec.read_bytes()), profile="yns-batch-claim-v11")))
        reference = project / "reference" / "namespace_project"
        reference.mkdir(parents=True)
        modules = ("__init__.py", "_origin.py", "direct_fixed_source.py", "direct_fixed_bid.py",
                   "direct_fixed_delivery.py")
        for module in modules + extra_modules:
            shutil.copyfile(PROJECT / "reference" / "namespace_project" / module, reference / module)
        env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(clone / "src"), str(clone))))
        command = ("import json,runpy,sys; "
                   "f=runpy.run_path('tools/build_project_contract.py')['build']; "
                   "print(json.dumps(f(sys.argv[1],sys.argv[2]),sort_keys=True))")
        result = subprocess.run([sys.executable, "-c", command, project.name, str(output)], cwd=clone,
                                env=env, stdout=subprocess.PIPE, text=True, check=True)
        return {"fourthgraph_revision": REVISION, "package": json.loads(result.stdout)}


def build(checkout, output, *, deploy=None):
    return build_package(checkout, output, name="namespace-direct-fixed", contract="direct-fixed", deploy=deploy)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", required=True, type=Path)
    parser.add_argument("--deploy", type=Path, help="versioned regtest cases JSON")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    deploy = None
    if args.deploy:
        from namespace_project.direct_fixed_source import load_deploy
        deploy = load_deploy(args.deploy)
    print(json.dumps(build(args.fourthgraph, args.output, deploy=deploy), sort_keys=True))


if __name__ == "__main__":
    main()
