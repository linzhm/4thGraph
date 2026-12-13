"""JSON transport for comparing 4thGraph builds and replaying fixtures."""

from pathlib import Path

from fourthgraph.benchmark.compare import SCHEMA, compare
from fourthgraph.cli.io import JsonParser, print_json, read_document
from fourthgraph.compiler.source import CompileError


def main(argv=None):
    parser = JsonParser(prog="4thgraph compare", description=__doc__)
    parser.add_argument("request", metavar="FILE|-")
    parser.add_argument("--output", type=Path, help="keep each compiled WASM bundle under this directory")
    try:
        args = parser.parse_args(argv)
        request, directory = read_document(args.request)
        result = compare(request, directory=directory, output=args.output)
    except (CompileError, ValueError, OSError) as error:
        code = getattr(error, "code", "compile_error" if isinstance(error, CompileError) else
                       "io_error" if isinstance(error, OSError) else "invalid_request")
        print_json({"schema": SCHEMA, "status": "failed", "diagnostic": {"code": code, "message": str(error)}})
        return 2
    print_json(result)
    return 0 if result["status"] == "passed" else 2
