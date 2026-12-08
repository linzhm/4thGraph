"""Build current-ABI namespace packages with a pinned 4thGraph packager."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


REVISION = "5ab83547dbf0ff930943b916a921c0287ef5837a"
PROJECT = Path(__file__).resolve().parents[1]
LEGACY = PROJECT / "reference" / "fourthgraph" / "yns"
FORTH = PROJECT / "forth"
CURRENT = PROJECT / "current"


def package(checkout, output, name, adapter, config, inputs):
    """Build one package in a temporary, pinned checkout; never edit the caller's worktree."""
    checkout = Path(checkout).resolve(strict=True)
    output = Path(output).resolve()
    with TemporaryDirectory(prefix="namespace-current-abi-") as directory:
        clone = Path(directory) / "4thGraph"
        subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout", "--", str(checkout), str(clone)], check=True)
        subprocess.run(["git", "-C", str(clone), "checkout", "--quiet", "--detach", REVISION], check=True)
        contract = clone / "projects" / name / "contract"
        contract.mkdir(parents=True)
        for source in inputs:
            target = "lease-template.script" if source.name == "template.script" else source.name
            shutil.copyfile(source, contract / target)
        shutil.copyfile(CURRENT / adapter / "main.go", contract / "main.go")
        spec = json.loads(config.read_bytes())
        spec["optional_exports"] = ["build_script_pubkey"]
        (contract / "project.json").write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
        env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(clone / "src"), str(clone))))
        command = ("import json,runpy,sys; "
                   "f=runpy.run_path('tools/build_project_contract.py')['build']; "
                   "print(json.dumps(f(sys.argv[1],sys.argv[2]),sort_keys=True))")
        result = subprocess.run([sys.executable, "-c", command, name, str(output)], cwd=clone, env=env,
                                stdout=subprocess.PIPE, text=True, check=True)
        return json.loads(result.stdout)


def build(checkout, output, lease_output):
    lease = package(checkout, lease_output, "namespace-lease", "lease", LEGACY / "lease" / "project.json",
                    [LEGACY / "lease" / "build_script.py", LEGACY / "lease" / "cases.json", FORTH / "lease.fth"])
    paired = package(checkout, output, "namespace-paired-lease", "paired", LEGACY / "paired-lease" / "project.json",
                     [LEGACY / "paired" / "build_script.py", LEGACY / "paired" / "cases.json",
                      FORTH / "paired.fth", FORTH / "paired-lease.fth", FORTH / "settlement.fth",
                      Path(lease_output) / "template.script"])
    return {"fourthgraph_revision": REVISION, "lease": lease, "paired_lease": paired}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", required=True, type=Path, help="checkout containing the pinned 4thGraph revision")
    parser.add_argument("--lease-output", required=True, type=Path)
    parser.add_argument("output", type=Path, help="paired-Lease package output")
    args = parser.parse_args()
    try:
        print(json.dumps(build(args.fourthgraph, args.output, args.lease_output), sort_keys=True))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"namespace current ABI build: {error}\n")


if __name__ == "__main__":
    main()
