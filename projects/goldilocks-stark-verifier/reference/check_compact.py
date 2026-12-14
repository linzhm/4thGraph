"""Compare selected running-sum layouts on both pinned fixtures."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from fourthgraph.verification.stark.cli import measure_stack
from fourthgraph.bsv.transaction import Input, Output, Transaction

import running_sum_package as package
from running_sum_matrix import STATEMENTS, abi_swap, proof_bytes


def check(fixtures, replay_root, go, layouts=package.LAYOUTS):
    for case in STATEMENTS:
        proof_bytes(case, fixtures / case / "native.proof")
    with TemporaryDirectory() as temp:
        for layout in layouts:
            packages = Path(temp) / layout
            for case, other in (("ordinary", "wrap"), ("wrap", "ordinary")):
                public = STATEMENTS[case]
                output = packages / case
                built = package.build(public, output, go, layout=layout)
                again = package.build(public, packages / (case + "-again"), go, layout=layout)
                package.require(built == again, "package build is not deterministic")
                result = package.replay(output / "manifest.json", built["sha256"], fixtures / case,
                                        layout=layout, replay_root=replay_root)
                lock = (output / "template.script").read_bytes()
                args = argparse.Namespace(packages=packages, fixtures=fixtures)
                swap = abi_swap(case, other, args, built["sha256"], expected_lock=lock, replay_root=replay_root)
                ok, peaks = measure_stack(lock, (fixtures / case / "unlock.bin").read_bytes())
                package.require(ok, "stack measurement failed")
                parent = Transaction((Input(b"\x01" * 32, 0),), (Output(2, lock),))
                yield dict(layout=layout, case=case, stack=peaks, swap=swap,
                           bundle=len(parent.serialize()) + result["spend_bytes"], **result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("replay_root", type=Path)
    parser.add_argument("--go", default="go")
    parser.add_argument("--layouts", nargs="+", choices=package.LAYOUTS, default=tuple(package.LAYOUTS))
    args = parser.parse_args()
    print(json.dumps(list(check(args.fixtures, args.replay_root, args.go, args.layouts)), indent=2))
