"""BSV testnet evidence from a pinned header or an operator-configured node."""

from base64 import b64encode
from decimal import Decimal
import json
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from lifecycle import integer, wire
from shared.transaction import Transaction, hash256
from wallet_receipt import BlockInclusion


MAX_HEIGHT = (1 << 32) - 1
PROBE_SCHEMA = "spv-token.testnet-probe/1"


def testnet_checkpoint(checkpoint):
    if checkpoint["network"] != "testnet":
        raise ValueError("checkpoint must be explicitly configured for BSV testnet")
    return {"height": integer(checkpoint["height"], maximum=MAX_HEIGHT),
            "block_hash": wire(checkpoint["block_hash"], 32).hex()}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class BsvRpc:
    def __init__(self, url, cookie):
        endpoint = urlsplit(url)
        if (endpoint.scheme != "http" or endpoint.hostname not in {"127.0.0.1", "::1", "localhost"}
                or endpoint.username is not None or endpoint.password is not None
                or endpoint.query or endpoint.fragment or endpoint.path not in ("", "/")):
            raise ValueError("use a loopback BSV node RPC endpoint without embedded credentials")
        self.url = url
        self.auth = b64encode(cookie.read_bytes().strip()).decode("ascii")
        self.http = build_opener(ProxyHandler({}), NoRedirect())

    def rpc(self, method, *params):
        payload = {"jsonrpc": "1.0", "id": "spv-token", "method": method, "params": params}
        request = Request(self.url, json.dumps(payload).encode(), {
            "Authorization": "Basic " + self.auth, "Content-Type": "application/json",
        })
        try:
            with self.http.open(request, timeout=15) as reply:
                result = json.load(reply, parse_float=Decimal)
        except HTTPError as error:
            if error.code != 500:
                raise
            with error:
                result = json.load(error, parse_float=Decimal)
        if result["error"] is not None:
            detail = result["error"]
            raise ValueError(f"RPC {method} rejected the request ({detail['code']}): {detail['message']}")
        return result["result"]


class TestnetNode(BsvRpc):
    def __init__(self, url, cookie, checkpoint):
        pin = testnet_checkpoint(checkpoint)
        super().__init__(url, cookie)
        chain = self.rpc("getblockchaininfo")
        if chain["chain"] != "test":
            raise ValueError("RPC node is not on testnet")
        self.network_info = self.rpc("getnetworkinfo")
        self.version = self.network_info["subversion"]
        if "Bitcoin SV" not in self.version:
            raise ValueError("RPC node is not running Bitcoin SV")
        self.height = integer(chain["blocks"], maximum=MAX_HEIGHT)
        self.tip = wire(chain["bestblockhash"], 32).hex()
        self.checkpoint_height = integer(pin["height"], maximum=self.height)
        self.checkpoint = pin["block_hash"]
        if self.block_at(self.checkpoint_height) != self.checkpoint:
            raise ValueError("the node chain does not contain the pinned checkpoint")
        if self.block_at(self.height) != self.tip:
            raise ValueError("the node's reported tip does not match its block at that height")
        self.header(self.checkpoint)
        self.header(self.tip)
    def block_at(self, height):
        return wire(self.rpc("getblockhash", height), 32).hex()

    def header(self, block):
        raw = wire(self.rpc("getblockheader", block, False), 80)
        if hash256(raw)[::-1].hex() != block:
            raise ValueError("RPC header bytes do not match their block ID")
        return raw

    def ensure_tip(self):
        if wire(self.rpc("getbestblockhash"), 32).hex() != self.tip:
            raise ValueError("the testnet node changed tips during verification")

    def observe(self, transaction, vout):
        row = self.rpc("gettxout", transaction.txid(), vout, True)
        if not row or wire(row["bestblock"], 32).hex() != self.tip:
            return "unknown"
        output = transaction.outputs[vout]
        value = row["value"]
        if (wire(row["scriptPubKey"]["hex"]) != output.script
                or type(value) not in (int, Decimal) or value * 100_000_000 != output.value):
            raise ValueError("RPC outpoint observation disagrees with the verified output")
        return "unspent"

    def report(self):
        return {"network": "testnet", "node": self.version, "evidence": "local-node-rpc",
                "checkpoint": {"height": self.checkpoint_height, "block_hash": self.checkpoint},
                "observed_tip": {"height": self.height, "block_hash": self.tip}}

    def submit(self, policy, artifact):
        if (artifact["network"] != "testnet" or artifact["script"] != "verified"
                or wire(artifact["policy_digest"], 32) != policy.digest):
            raise ValueError("expected a validated assembly artifact for this testnet policy")
        transaction = Transaction.parse(wire(artifact["signed_transaction"]))
        if transaction.txid() != wire(artifact["txid"], 32).hex():
            raise ValueError("assembled transaction does not match the artifact txid")
        if len(transaction.inputs) != 4 or len(transaction.outputs) != 4:
            raise ValueError("assembled transaction is outside the Two-Slot layout")
        expected = (policy.companion, policy.verifier)
        for item, lock in zip(transaction.inputs[:2], expected, strict=True):
            row = self.rpc("gettxout", item.txid[::-1].hex(), item.vout, True)
            if not row:
                try:
                    known = self.rpc("getrawtransaction", transaction.txid(), False)
                except ValueError:
                    raise ValueError("a required testnet funding outpoint is unavailable") from None
                if wire(known) != transaction.serialize():
                    raise ValueError("a required testnet funding outpoint is unavailable")
                return {"network": "testnet", "txid": transaction.txid(), "submission": "already-known",
                        "inclusion": "unchecked", "current_spend": "unknown"}
            if wire(row["bestblock"], 32).hex() != self.tip or wire(row["scriptPubKey"]["hex"]) != lock:
                raise ValueError("testnet funding does not match the adopted tip and approved locks")
        self.ensure_tip()
        txid = self.rpc("sendrawtransaction", transaction.serialize().hex())
        if txid != transaction.txid():
            raise ValueError("the testnet node returned a different submitted transaction ID")
        return {"network": "testnet", "txid": txid, "submission": "accepted-by-node",
                "inclusion": "unchecked", "current_spend": "unknown"}


class AdoptedTestnetHeaders:
    """Read only the proof heights from the validating node's adopted chain."""

    def __init__(self, node):
        self.node = node
        self.headers = self
        self.blocks = {}

    def __len__(self):
        return self.node.height + 1

    def __getitem__(self, height):
        if not 0 <= height < len(self):
            raise ValueError("header height is outside the node chain")
        if height not in self.blocks:
            block = self.node.block_at(height)
            self.blocks[height] = block, self.node.header(block)
        return self.blocks[height][1]

    def confirmations(self, inclusion):
        if self[inclusion.height] != inclusion.header:
            raise ValueError("block is outside the adopted testnet chain")
        return len(self) - inclusion.height

    def ensure_snapshot(self):
        self.node.ensure_tip()
        for height, (block, _) in self.blocks.items():
            if self.node.block_at(height) != block:
                raise ValueError("a receipt block changed during verification")
        self.node.ensure_tip()


def verify_probe(probe, header, height):
    if probe["schema"] != PROBE_SCHEMA or integer(probe["height"], maximum=MAX_HEIGHT) != height:
        raise ValueError("expected a testnet transaction probe at the selected height")
    if wire(probe["header"], 80) != header:
        raise ValueError("probe header does not match the selected block")
    raw = wire(probe["raw"])
    if len(raw) == 64:
        raise ValueError("64-byte transactions are ambiguous in a Bitcoin Merkle proof")
    txid = Transaction.parse(raw).txid_wire()
    if txid[::-1] != wire(probe["txid"], 32):
        raise ValueError("probe transaction bytes do not match the selected txid")
    inclusion = BlockInclusion(header, height, probe["index"], probe["leaf_count"],
                               tuple(wire(sibling, 32) for sibling in probe["siblings"]))
    inclusion.verify(txid)
    return {"txid": txid[::-1].hex(), "height": height, "block_hash": inclusion.block_hash()[::-1].hex(),
            "index": inclusion.index}


def preflight_checkpoint(checkpoint, probe):
    pin = testnet_checkpoint(checkpoint)
    header = wire(probe["header"], 80)
    if hash256(header)[::-1].hex() != pin["block_hash"]:
        raise ValueError("probe header does not match the pinned testnet checkpoint")
    return {"network": "testnet", "evidence": "pinned-testnet-header", "checkpoint": pin,
            "probe": verify_probe(probe, header, pin["height"]), "inclusion": "verified",
            "confirmations": None, "current_spend": "unknown"}


def preflight_report(url, cookie, checkpoint, probe=None):
    node = TestnetNode(url, cookie, checkpoint)
    result = {**node.report(), "inclusion": "unchecked", "current_spend": "unknown"}
    if probe is None:
        node.ensure_tip()
        return result
    chain = AdoptedTestnetHeaders(node)
    height = integer(probe["height"], maximum=node.height)
    observed = verify_probe(probe, chain[height], height)
    chain.ensure_snapshot()
    return {**result, "probe": observed, "inclusion": "verified", "confirmations": len(chain) - height}
