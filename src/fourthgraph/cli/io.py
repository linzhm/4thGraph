"""JSON command transport."""

import argparse
import json
from pathlib import Path
import sys


class JsonParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def read_document(name):
    if name == "-":
        return json.load(sys.stdin, object_pairs_hook=_unique_object), Path.cwd()
    path = Path(name)
    return json.loads(path.read_bytes(), object_pairs_hook=_unique_object), path.parent


def print_json(result):
    print(json.dumps(result, sort_keys=True))
