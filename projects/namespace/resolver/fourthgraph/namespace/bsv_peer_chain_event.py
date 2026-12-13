"""Verify a notified transaction on an independently approved direct Lease view."""

from hashlib import sha256
from pathlib import Path
import subprocess
import sys

from bsv_direct_lookup import WORKER_TIMEOUT, _check_profile
from bsv_offchain_authority import HASH256, _hash, _height, _point, _wire_point
from bsv_zone_io import decode, json_bytes
from yns_bsv_coverage import MAX_VOUT, _hash_bytes
from yns_direct_fixed_source import DIRECT_FIXED_REVISION
from yns_fourthgraph import _fields, _integer
from yns_gossip import DEFAULT_TRANSACTION_BYTES, ConfirmedEvents


MAX_VIEW_BYTES = 4 * 1024 * 1024
MAX_REQUEST_BYTES = MAX_VIEW_BYTES + 2 * DEFAULT_TRANSACTION_BYTES + 4096
MAX_RESULT_BYTES = 512


class DirectChainEventVerifier:
    """Check inclusion and optional spent input without activating a route or a view."""

    def __init__(self, chain_config):
        required = {"profile", "rules", "chain", "root_outpoint", "view", "fourthgraph"}
        if not isinstance(chain_config, dict) or not required <= chain_config.keys():
            raise ValueError("expected a local direct chain configuration")
        _check_profile(chain_config)
        self.chain = _hash(chain_config["chain"], HASH256, "chain genesis")
        self.rules = chain_config["rules"]
        self._root = _point(chain_config["root_outpoint"])
        view = _fields("approved chain view", chain_config["view"],
                       ("checkpoint", "headers", "transaction_counts", "target", "height"))
        raw = json_bytes(view)
        if len(raw) > MAX_VIEW_BYTES:
            raise ValueError("approved chain view exceeds the byte limit")
        self._view = decode(raw)
        self._confirmations = frozenset(
            sha256(sha256(bytes.fromhex(header)).digest()).digest()[::-1].hex() for header in self._view["headers"]
        )
        self.target = _hash(view["target"], HASH256, "approved block hash")
        self.height = _height(view["height"])
        self._checkout = str(Path(chain_config["fourthgraph"]).resolve())

    @property
    def root_outpoint(self):
        return _wire_point(self._root)

    def may_confirm(self, block_hash):
        """Skip a body fetch when its block is missing from the local approved range."""
        return block_hash in self._confirmations

    def verify(self, event, reference, *, spent_outpoint=None):
        """Verify the exact txid and confirmation. The caller binds the advertised body bytes."""
        _fields("gossip event", event, ("transaction_hex", "block_hash", "position", "siblings"))
        if not isinstance(reference, dict) or not {"txid", "block_hash"} <= reference.keys():
            raise ValueError("event reference requires a txid and confirmation block")
        txid = _hash(reference["txid"], HASH256, "event transaction ID")
        block = _hash(reference["block_hash"], HASH256, "event confirmation block")
        position = _integer("event position", event["position"], MAX_VOUT)
        tx = event["transaction_hex"]
        siblings = event["siblings"]
        if block != event["block_hash"]:
            raise ValueError("event confirmation block differs from its reference")
        if (not isinstance(tx, str) or not 0 < len(tx) <= 2 * DEFAULT_TRANSACTION_BYTES
                or not isinstance(siblings, list) or len(siblings) > MAX_VOUT.bit_length()):
            raise ValueError("event transaction or inclusion path exceeds its byte limit")
        for sibling in siblings:
            _hash(sibling, HASH256, "event Merkle sibling")
        spent = None if spent_outpoint is None else _wire_point(_point(spent_outpoint))
        request = json_bytes({"checkout": self._checkout, "view": self._view,
                              "event": event, "txid": txid, "spent_outpoint": spent})
        if len(request) > MAX_REQUEST_BYTES:
            raise ValueError("chain event verification request exceeds its byte limit")
        try:
            raw = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve())], input=request,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 timeout=WORKER_TIMEOUT, check=True).stdout
        except (OSError, subprocess.SubprocessError) as error:
            raise ValueError("chain event did not verify against the locally approved view") from error
        if not raw or len(raw) > MAX_RESULT_BYTES:
            raise ValueError("invalid chain event verification result size")
        result = _fields("verified chain event", decode(raw),
                         ("txid", "block_hash", "position", "height", "input_index", "target", "target_height"))
        if (result["txid"], result["block_hash"], result["position"], result["target"], result["target_height"]) != (
                txid, block, position, self.target, self.height):
            raise ValueError("chain event verification result changed its transaction or view")
        return result


def _verify(feed, view, event, txid, spent_outpoint):
    target, height = view["target"], view["height"]
    if feed.target_height(target) != height:
        raise ValueError("registered target differs from its approved height")
    block = event["block_hash"]
    confirmation = feed.target_height(block)
    if feed.block_at_height(target, confirmation) != block:
        raise ValueError("event did not confirm on the approved branch")
    observed = feed.validate_event(event)
    if observed["txid"] != txid or observed["block_hash"] != block:
        raise ValueError("event differs from its referenced transaction or confirmation")

    input_index = None
    if spent_outpoint is not None:
        prev = _hash_bytes("tracked outpoint txid", spent_outpoint["txid"]), spent_outpoint["vout"]
        tx = feed.tx.Transaction.parse(bytes.fromhex(event["transaction_hex"]))
        matches = [index for index, row in enumerate(tx.inputs) if (row.txid, row.vout) == prev]
        if len(matches) != 1:
            raise ValueError("event must spend the configured tracked outpoint exactly once")
        input_index = matches[0]
    return {**observed, "position": event["position"], "height": confirmation,
            "input_index": input_index, "target": target, "target_height": height}


def _worker():
    import yns_namespace

    raw = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
    if not raw or len(raw) > MAX_REQUEST_BYTES:
        raise ValueError("invalid chain event verification request size")
    request = decode(raw)
    view, checkout = request["view"], request["checkout"]
    yns_namespace.FOURTHGRAPH_REVISION = DIRECT_FIXED_REVISION
    with yns_namespace.approved_session(checkout):
        feed = ConfirmedEvents(view["checkpoint"], checkout)
        feed.register_branch(view["headers"], view["transaction_counts"], target=view["target"])
        result = _verify(feed, view, request["event"], request["txid"], request["spent_outpoint"])
    sys.stdout.buffer.write(json_bytes(result))


if __name__ == "__main__":
    _worker()
