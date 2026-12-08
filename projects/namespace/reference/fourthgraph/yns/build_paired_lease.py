"""Build the rooted node fixture's BID/SETTLE package with the 4thGraph packager."""

import argparse
import json
from pathlib import Path
import runpy
import shutil
import subprocess
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
FOURTHGRAPH = HERE.parent
SOURCES = ("build_script.py", "cases.json", "main.go")


def build(checkout, output):
    package = runpy.run_path(str(FOURTHGRAPH / "project" / "build.py"))["build_contract"]
    with TemporaryDirectory(prefix="yns-paired-lease-") as directory:
        work = Path(directory)
        lease_sources = [HERE / "lease" / name for name in (*SOURCES, "project.json")]
        lease_sources.append(FOURTHGRAPH / "lease" / "lease.fth")
        package(checkout, work / "lease", "yns-lease-fixture", lease_sources)
        lease_template = work / "lease-template.script"
        shutil.copyfile(work / "lease" / "template.script", lease_template)

        sources = [HERE / "paired" / name for name in SOURCES]
        sources.append(HERE / "paired-lease" / "project.json")
        sources.extend(FOURTHGRAPH / "paired_auction" / name
                       for name in ("paired.fth", "paired-lease.fth", "settlement.fth"))
        return package(checkout, output, "yns-paired-lease-fixture", [*sources, lease_template])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", type=Path, required=True)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(build(args.fourthgraph, args.output), sort_keys=True))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"paired Lease build: {error}\n")


if __name__ == "__main__":
    main()
