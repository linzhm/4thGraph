"""Fixture bridge for public signer-callback shape; never signs or accesses a wallet."""
import json
import sys

message = json.load(sys.stdin)
operation = message["operation"]
if operation in ("prepare", "prepareWallet"):
    count = message["project"].removeprefix("arity-")
    arguments = None if count == "missing" else ["01"] * int(count)
    if operation == "prepareWallet":
        result = dict(algorithm="fixture", payloadKind="digest", signatureFormat="fixture", sighash=0x41)
        if arguments is not None:
            result["arguments"] = arguments
    else:
        result = arguments
else:
    assert operation in ("finish", "finishWallet")
    assert message["signature"] == "02"
    assert len(message["arguments"]) in (1, 2)
    result = "03"
print(json.dumps(dict(ok=True, result=result)))
