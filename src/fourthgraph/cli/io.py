"""JSON command transport."""

import argparse
import json
from pathlib import Path
import sys


class JsonParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def read_document(name):
    if name == "-":
        return json.load(sys.stdin), Path.cwd()
    path = Path(name)
    return json.loads(path.read_bytes()), path.parent


def print_json(result):
    print(json.dumps(result, sort_keys=True))
