"""Summarize an existing signed-100 CLI report. Never certify a chain view."""
import json
import sys


def main():
    row = json.load(sys.stdin)
    if (not isinstance(row, dict) or row.get("scope") != "synthetic_leased_zone"
            or row.get("name") != "api.pay.mo" or row.get("chain_verified") is not False
            or row.get("resolution") != "unavailable" or "value" in row):
        raise ValueError("expected an unavailable signed-100 report")
    history = row.get("separate_history", {})
    missing = row.get("missing")
    if not isinstance(history, dict) or not isinstance(missing, list) or not all(
            isinstance(key, str) for key in missing):
        raise ValueError("invalid report fields")
    terminal = history.get("terminal")
    print(json.dumps(dict(
        current="unavailable", expected_apex="pay.mo", supplied_terminal=terminal,
        history_status=("absent" if not terminal else
                        "name_mismatch" if terminal != "pay.mo" else "unverified"),
        missing=sorted(set(missing) | {"authenticated_parent_child_issuance"}),
        publication_reported=row.get("publication"),
    ), sort_keys=True))
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ValueError as error:
        sys.exit(str(error))
