"""Build YNS using the pinned 4thGraph project packager in an isolated clone."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


FOURTHGRAPH_REVISION = "e3fad76214d1587f69ef56969ec4a8dae5606716"
PROJECT = "yns-settlement-probe"
SOURCES = ("project.json", "cases.json", "build_script.py", "main.go", "settle.fth")


def build_contract(checkout, output, name, sources):
    checkout = Path(checkout).resolve(strict=True)
    output = Path(output).resolve()
    with TemporaryDirectory(prefix="yns-project-build-") as work:
        clone = Path(work) / "4thGraph"
        subprocess.run(
            ["git", "clone", "--quiet", "--shared", "--no-checkout", "--", str(checkout), str(clone)],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(clone), "checkout", "--quiet", "--detach", FOURTHGRAPH_REVISION],
            check=True,
        )
        project = clone / "projects" / name / "contract"
        project.mkdir(parents=True)
        for source in sources:
            shutil.copyfile(source, project / source.name)
        env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(clone / "src"), str(clone))))
        command = (
            "import json, runpy, sys; "
            "build = runpy.run_path('tools/build_project_contract.py')['build']; "
            "print(json.dumps(build(sys.argv[1], sys.argv[2]), sort_keys=True))"
        )
        result = subprocess.run(
            [sys.executable, "-c", command, name, str(output)],
            cwd=clone, env=env, stdout=subprocess.PIPE, text=True, check=True,
        )
    return json.loads(result.stdout)


def build(checkout, output):
    return build_contract(checkout, output, PROJECT, [Path(__file__).with_name(name) for name in SOURCES])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", required=True, type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        result = build(args.fourthgraph, args.output)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
