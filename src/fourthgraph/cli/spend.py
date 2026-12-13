"""Offline input validation command."""

from fourthgraph.bsv.engine import CONTEXT_PIN
from fourthgraph.bsv.spend_validation import SCHEMA, validate_spend
from fourthgraph.cli.io import JsonParser, print_json, read_document


def main(argv):
    parser = JsonParser(prog="4thgraph validate-spend", description=__doc__)
    parser.add_argument("request", help="JSON file or - for stdin")
    parser.add_argument("--engine-commit", default=CONTEXT_PIN, help="exact installed Chain-gang commit for comparison")
    try:
        args = parser.parse_args(argv)
        request, _ = read_document(args.request)
    except (ValueError, OSError) as error:
        result = {"schema": SCHEMA, "status": "request_error", "diagnostic": str(error)}
    else:
        result = validate_spend(request, engine_commit=args.engine_commit)
    print_json(result)
    return {"accepted": 0, "engine_error": 1, "request_error": 2, "rejected": 3}[result["status"]]
