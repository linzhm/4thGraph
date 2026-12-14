"""Build the experimental Path WASM using the pinned 4thGraph packager."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from build import REVISION, PROJECT


def build(checkout, output, *, five=False, v9=False):
    checkout = Path(checkout).resolve(strict=True)
    output = Path(output).resolve()
    with TemporaryDirectory(prefix="namespace-character-path-") as directory:
        clone = Path(directory) / "4thGraph"
        subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout", "--", str(checkout), str(clone)], check=True)
        subprocess.run(["git", "-C", str(clone), "checkout", "--quiet", "--detach", REVISION], check=True)
        project = clone / "projects" / "namespace-character-path"
        shutil.copytree(PROJECT / "forth", project / "forth")
        shutil.copytree(PROJECT / "contract" / "character-path", project / "contract")
        shutil.copytree(PROJECT / "reference" / "namespace_project", project / "reference" / "namespace_project",
                        ignore=shutil.ignore_patterns("__pycache__"))
        if five or v9:
            selected = "cases.raises-five-v9.json" if v9 else "cases.auction-five-v4.json"
            shutil.copyfile(PROJECT / "contract/direct-fixed" / selected,
                            project / "contract/cases.json")
        env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(clone / "src"), str(clone))))
        command = ("import json,runpy,sys; "
                   "f=runpy.run_path('tools/build_project_contract.py')['build']; "
                   "print(json.dumps(f(sys.argv[1],sys.argv[2]),sort_keys=True))")
        result = subprocess.run([sys.executable, "-c", command, project.name, str(output)], cwd=clone,
                                env=env, stdout=subprocess.PIPE, text=True, check=True)
        return {"fourthgraph_revision": REVISION, "package": json.loads(result.stdout)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", required=True, type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.fourthgraph, args.output), sort_keys=True))


if __name__ == "__main__":
    main()
