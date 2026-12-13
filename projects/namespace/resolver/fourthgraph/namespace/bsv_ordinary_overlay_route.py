"""Verify one ordinary direct Overlay route before staging or activation."""

from os import environ
from pathlib import Path
import sys
from types import SimpleNamespace

from bsv_direct_lookup import direct_query, direct_verify
from bsv_signed_overlay_backend import MAX_CONFIG_BYTES
from bsv_zone_io import decode, json_bytes


def verify_ordinary_route(config, *, checkout=None, wasm=None):
    if "signed_record" in config or "zone_store" in config or "delegation" in config["payload"]:
        raise ValueError("expected ordinary direct Overlay evidence")
    name, kind = config["name"], config["kind"]
    if direct_query(name, kind)[0] != config["domain"]:
        raise ValueError("ordinary Overlay domain does not match its configured query")
    checkout = Path(environ["YNS_DIRECT_FOURTHGRAPH"] if checkout is None else checkout)
    if wasm is None:
        wasm = SimpleNamespace(manifest=Path(environ["YNS_DIRECT_ZONE_MANIFEST"]),
                               manifest_sha256=environ["YNS_DIRECT_ZONE_MANIFEST_SHA256"])
    if not checkout.is_absolute() or not Path(wasm.manifest).is_absolute():
        raise ValueError("ordinary recovery requires absolute paths to the local verifier")
    chain = {key: config[key] for key in ("profile", "chain", "rules", "root_outpoint", "view")}
    result = direct_verify(wasm, {**chain, "fourthgraph": checkout}, name, kind, config["payload"])
    if result["status"] not in {"record", "record_absent"}:
        raise ValueError("ordinary Overlay evidence did not verify a current record or absence")
    return result["lease"]["lease_outpoint"]


if __name__ == "__main__":
    try:
        raw = sys.stdin.buffer.read(MAX_CONFIG_BYTES + 1)
        if not raw or len(raw) > MAX_CONFIG_BYTES:
            raise ValueError("invalid ordinary Overlay configuration size")
        sys.stdout.buffer.write(json_bytes(verify_ordinary_route(decode(raw))))
    except (OSError, KeyError, TypeError, ValueError) as error:
        sys.exit(str(error)[:512])
