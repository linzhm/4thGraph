"""Identity of the installed chain-gang consensus evaluator."""

from importlib.metadata import distribution
import json

CONTEXT_PIN = "74676b9c002c452e7f21a9ed9265f4972bef03f6"
VERIFIER_PIN = "a984c80ccdf40d7c33a3323725d22dec6f1c261f"
VERIFIER_VERSION = "0.14.0"


def chain_metadata():
    installed = distribution("tx-engine")
    origin = json.loads(installed.read_text("direct_url.json") or "{}")
    return {"version": installed.version, "commit": origin.get("vcs_info", {}).get("commit_id")}
