"""Build or check the three key-independent ML-DSA payment templates offline."""

import argparse

from fips204 import PARAMETER_SETS
from payment_template import artifact_path
from polynomial import DEGREE
from script import compile_payment_template
from template_artifact import decode_artifact, dump_artifact
from fourthgraph.bsv.script_template import reserved_slot_offsets


def build_artifact(parameters):
    compiled = compile_payment_template(parameters)
    pointwise_count = parameters.rows * (parameters.columns + 1) * DEGREE
    offsets = reserved_slot_offsets(compiled)
    if len(offsets) != pointwise_count + 1:
        raise ValueError("unexpected number of payment template slots")
    return dump_artifact(compiled, offsets)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="check the committed template instructions and slots")
    args = parser.parse_args()
    for parameters in PARAMETER_SETS:
        path = artifact_path(parameters)
        data = build_artifact(parameters)
        template = decode_artifact(data)
        if args.check:
            if decode_artifact(path.read_bytes()) != template:
                raise ValueError(f"stale payment template: {path}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        print(f"{parameters.name} {template.template_hash} ({len(data):,} artifact bytes)")


if __name__ == "__main__":
    main()
