"""Build the direct Lease owner operations with the pinned Namespace packager."""

import argparse
import json
from pathlib import Path

from build_direct_fixed import build_package


def build(checkout, output, *, deploy=None):
    return build_package(checkout, output, name="namespace-direct-lease", contract="direct-lease",
                         deploy=deploy, extra_modules=("direct_fixed_lease.py",))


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
