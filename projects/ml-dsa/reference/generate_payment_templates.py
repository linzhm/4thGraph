"""Build or check the three key-independent ML-DSA payment templates offline."""

import argparse

from fips204 import PARAMETER_SETS, pure_message_prefix
from payment_template import SLOT, artifact_path
from polynomial import DEGREE
from script import compile_payment_body
from template_artifact import decode_artifact, dump_artifact
from fourthgraph.bsv.script import push, script_operations


def build_artifact(parameters):
    dummy_key = bytes(parameters.public_key_bytes)
    compiled = compile_payment_body(dummy_key, encode_pointwise=lambda _: SLOT)
    prefix = push(pure_message_prefix(dummy_key, b""))
    pointwise_count = parameters.rows * (parameters.columns + 1) * DEGREE
    body = bytearray()
    offsets = []
    saw_prefix = False
    for operation in script_operations(compiled):
        if operation == prefix:
            if saw_prefix or len(offsets) != pointwise_count:
                raise ValueError("unexpected payment message prefix slot")
            operation = SLOT
            saw_prefix = True
        elif operation == SLOT and saw_prefix:
            raise ValueError("unexpected pointwise slot after the message prefix")
        if operation == SLOT:
            offsets.append(len(body))
        body.extend(operation)
    if not saw_prefix:
        raise ValueError("missing payment message prefix slot")
    return dump_artifact(bytes(body), tuple(offsets))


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
