"""Identity of the installed chain-gang consensus evaluator."""

from importlib.metadata import distribution
import json

CONTEXT_PIN = "74676b9c002c452e7f21a9ed9265f4972bef03f6"


def chain_metadata():
    installed = distribution("tx-engine")
    origin = json.loads(installed.read_text("direct_url.json") or "{}")
    return {"version": installed.version, "commit": origin.get("vcs_info", {}).get("commit_id")}
