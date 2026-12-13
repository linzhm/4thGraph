"""BSV testnet evidence from a pinned header or an operator-configured node."""

from base64 import b64encode
from decimal import Decimal
from hashlib import sha256
import json
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from lifecycle import integer, wire
from proof_lineage import parse_outpoint
from shared.transaction import Transaction, hash256
from wallet_receipt import BlockInclusion


MAX_HEIGHT = (1 << 32) - 1
PROBE_SCHEMA = "spv-token.testnet-probe/1"
TSC_SNAPSHOT_SCHEMA = "spv-token.testnet-tsc-snapshot/1"


def testnet_checkpoint(checkpoint):
    if checkpoint["network"] != "testnet":
        raise ValueError("checkpoint must be explicitly configured for BSV testnet")
    return {"height": integer(checkpoint["height"], maximum=MAX_HEIGHT),
            "block_hash": wire(checkpoint["block_hash"], 32).hex()}


class RpcError(ValueError):
    def __init__(self, method, code, message):
        self.code = code
        super().__init__(f"RPC {method} rejected the request ({code}): {message}")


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
            raise RpcError(method, detail["code"], detail["message"])
        return result["result"]

    def block_at(self, height):
        return wire(self.rpc("getblockhash", height), 32).hex()

    def header(self, block):
        raw = wire(self.rpc("getblockheader", block, False), 80)
        if hash256(raw)[::-1].hex() != block:
            raise ValueError("RPC header bytes do not match their block ID")
        return raw


class SelectedNode(BsvRpc):
    def __init__(self, url, cookie, checkpoint, *, network):
        if network not in ("regtest", "testnet") or checkpoint["network"] != network:
            raise ValueError("checkpoint and validating node must use the explicitly selected network")
        self.network = network
        super().__init__(url, cookie)
        chain = self.rpc("getblockchaininfo")
        if chain["chain"] != ("test" if network == "testnet" else "regtest"):
            raise ValueError(f"RPC node is not on {network}")
        self.network_info = self.rpc("getnetworkinfo")
        self.header_height = chain.get("headers")
        self.version = self.network_info["subversion"]
        if "Bitcoin SV" not in self.version:
            raise ValueError("RPC node is not running Bitcoin SV")
        self.height = integer(chain["blocks"], maximum=MAX_HEIGHT)
        self.tip = wire(chain["bestblockhash"], 32).hex()
        self.checkpoint_height = integer(checkpoint["height"], maximum=self.height)
        self.checkpoint = wire(checkpoint["block_hash"], 32).hex()
        if self.block_at(self.checkpoint_height) != self.checkpoint:
            raise ValueError("the node chain does not contain the pinned checkpoint")
        if self.block_at(self.height) != self.tip:
            raise ValueError("the node's reported tip does not match its block at that height")
        self.header(self.checkpoint)
        self.header(self.tip)

    def ensure_tip(self):
        if wire(self.rpc("getbestblockhash"), 32).hex() != self.tip:
            raise ValueError(f"the {self.network} node changed tips during verification")

    def observe(self, transaction, vout):
        return observe_outpoint(self, transaction, vout)

    def report(self):
        return {"network": self.network, "node": self.version, "evidence": "local-node-rpc",
                "checkpoint": {"height": self.checkpoint_height, "block_hash": self.checkpoint},
                "observed_tip": {"height": self.height, "block_hash": self.tip}}


class TestnetNode(SelectedNode):
    def __init__(self, url, cookie, checkpoint):
        testnet_checkpoint(checkpoint)
        super().__init__(url, cookie, checkpoint, network="testnet")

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


def observe_outpoint(node, transaction, vout):
    row = node.rpc("gettxout", transaction.txid(), vout, True)
    if not row or wire(row["bestblock"], 32).hex() != node.tip:
        return "unknown"
    output = transaction.outputs[vout]
    value = row["value"]
    if (wire(row["scriptPubKey"]["hex"]) != output.script
            or type(value) not in (int, Decimal) or value * 100_000_000 != output.value):
        raise ValueError("RPC outpoint observation disagrees with the verified output")
    return "unspent"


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


def verify_probe(probe, header, height, *, outpoint=None):
    if probe["schema"] != PROBE_SCHEMA or integer(probe["height"], maximum=MAX_HEIGHT) != height:
        raise ValueError("expected a testnet transaction probe at the selected height")
    if wire(probe["header"], 80) != header:
        raise ValueError("probe header does not match the selected block")
    raw = wire(probe["raw"])
    if len(raw) == 64:
        raise ValueError("64-byte transactions are ambiguous in a Bitcoin Merkle proof")
    transaction = Transaction.parse(raw)
    txid = transaction.txid_wire()
    if txid[::-1] != wire(probe["txid"], 32):
        raise ValueError("probe transaction bytes do not match the selected txid")
    inclusion = BlockInclusion(header, height, probe["index"], probe["leaf_count"],
                               tuple(wire(sibling, 32) for sibling in probe["siblings"]))
    inclusion.verify(txid)
    result = {"txid": txid[::-1].hex(), "height": height, "block_hash": inclusion.block_hash()[::-1].hex(),
              "index": inclusion.index}
    if outpoint is not None:
        expected_txid, vout = parse_outpoint(outpoint)
        if expected_txid != txid:
            raise ValueError("selected outpoint belongs to a different transaction")
        if vout >= len(transaction.outputs):
            raise ValueError("probe transaction does not contain the selected output")
        output = transaction.outputs[vout]
        result.update(outpoint=f"{result['txid']}:{vout}", satoshis=output.value,
                      output_sha256=sha256(output.serialize()).hexdigest())
    return result


def proof_nodes(proof, txid, block, leaf_count):
    if (proof.get("targetType", "hash") != "hash" or wire(proof["target"], 32).hex() != block
            or wire(proof["txOrId"], 32).hex() != txid):
        raise ValueError("node Merkle proof identifies a different transaction or block")
    index = integer(proof["index"], maximum=leaf_count - 1)
    nodes = proof["nodes"]
    if not isinstance(nodes, list) or len(nodes) != (leaf_count - 1).bit_length():
        raise ValueError("node Merkle proof has the wrong number of nodes")
    siblings = []
    position, width, current = index, leaf_count, wire(txid, 32)[::-1]
    for entry in nodes:
        if entry == "*":
            if (position ^ 1) < width:
                raise ValueError("node Merkle proof uses an unexpected duplicate-last marker")
            sibling = current
        else:
            sibling = wire(entry, 32)[::-1]
        siblings.append(sibling.hex())
        current = hash256(sibling + current if position & 1 else current + sibling)
        position //= 2
        width = (width + 1) // 2
    return index, siblings


def export_probe(node, txid, *, height=None, raw=None):
    """Build an independently verifiable inclusion packet for a selected mined transaction."""
    txid = wire(txid, 32).hex()
    reported_block = None
    if height is None:
        transaction = node.rpc("getrawtransaction", txid, True)
        if "blockhash" not in transaction:
            raise ValueError("the node has not confirmed the selected transaction")
        reported_block = wire(transaction["blockhash"], 32).hex()
        metadata = node.rpc("getblockheader", reported_block, True)
        height = metadata["height"]
        if raw is None:
            raw = wire(transaction["hex"])
    height = integer(height, maximum=node.height)
    chain = AdoptedTestnetHeaders(node)
    header = chain[height]
    block = hash256(header)[::-1].hex()
    if reported_block is None:
        metadata = node.rpc("getblockheader", block, True)
    elif reported_block != block:
        raise ValueError("the transaction's reported block is outside the adopted chain")
    if (wire(metadata["hash"], 32).hex() != block or integer(metadata["height"], maximum=node.height) != height
            or wire(metadata["merkleroot"], 32)[::-1] != header[36:68]):
        raise ValueError("node header metadata differs from the adopted block")
    if "num_tx" not in metadata:
        raise ValueError("the node has no transaction count for the selected block")
    leaf_count = integer(metadata["num_tx"], minimum=1, maximum=MAX_HEIGHT)
    if raw is None:
        raw = wire(node.rpc("getrawtransaction", txid, False))
    if hash256(raw)[::-1].hex() != txid:
        raise ValueError("raw transaction bytes do not match the selected txid")

    if leaf_count == 1:
        index, siblings = 0, []
    else:
        proof = node.rpc("getmerkleproof2", block, txid, False, "hash", "json")
        index, siblings = proof_nodes(proof, txid, block, leaf_count)
    probe = {"schema": PROBE_SCHEMA, "txid": txid, "raw": raw.hex(), "header": header.hex(), "height": height,
             "index": index, "leaf_count": leaf_count, "siblings": siblings}
    verify_probe(probe, header, height)
    chain.ensure_snapshot()
    return probe


def preflight_checkpoint(checkpoint, probe, *, outpoint=None):
    pin = testnet_checkpoint(checkpoint)
    header = wire(probe["header"], 80)
    if hash256(header)[::-1].hex() != pin["block_hash"]:
        raise ValueError("probe header does not match the pinned testnet checkpoint")
    height = pin["height"]
    if probe["schema"] == TSC_SNAPSHOT_SCHEMA:
        if probe["network"] != "testnet" or integer(probe["height"], maximum=MAX_HEIGHT) != height:
            raise ValueError("expected a saved Testnet TSC snapshot at the selected height")
        raw = wire(probe["raw"])
        txid = hash256(raw)[::-1].hex()
        leaf_count = integer(probe["leaf_count"], minimum=1, maximum=MAX_HEIGHT)
        index, siblings = proof_nodes(probe["proof"], txid, pin["block_hash"], leaf_count)
        probe = {"schema": PROBE_SCHEMA, "txid": txid, "raw": raw.hex(), "header": header.hex(),
                 "height": height, "index": index, "leaf_count": leaf_count, "siblings": siblings}
    return {"network": "testnet", "evidence": "pinned-testnet-header", "checkpoint": pin,
            "probe": verify_probe(probe, header, height, outpoint=outpoint), "inclusion": "verified",
            "confirmations": None, "current_spend": "unknown"}


def preflight_report(url, cookie, checkpoint, probe=None, *, node_policy=False, script_probe=None):
    node = TestnetNode(url, cookie, checkpoint)
    result = {**node.report(), "inclusion": "unchecked", "current_spend": "unknown"}
    if node_policy or script_probe is not None:
        from testnet_script_probe import check_probe, sample_policy

        policy = sample_policy(node)
        result["node_policy"] = policy
        if script_probe is not None:
            result["script_probe"] = check_probe(node, script_probe, policy)
    if probe is None:
        node.ensure_tip()
        return result
    chain = AdoptedTestnetHeaders(node)
    height = integer(probe["height"], maximum=node.height)
    observed = verify_probe(probe, chain[height], height)
    chain.ensure_snapshot()
    return {**result, "probe": observed, "inclusion": "verified", "confirmations": len(chain) - height}


def node_amount(value):
    if type(value) not in (int, Decimal) or not Decimal(value).is_finite():
        raise ValueError("node returned an invalid satoshi amount")
    satoshis = value * 100_000_000
    if satoshis != int(satoshis):
        raise ValueError("node returned an amount below satoshi precision")
    return integer(int(satoshis))


def observed_relay_floors(node):
    relay = node.network_info.get("relayfee")
    minimum = node.rpc("getmempoolinfo").get("mempoolminfee")
    return {"relay_satoshis_per_kb": node_amount(relay) if relay is not None else None,
            "mempool_min_satoshis_per_kb": node_amount(minimum) if minimum is not None else None}


def fee_at_floor(size, *rates):
    observed = [rate for rate in rates if rate is not None]
    return (max(observed) * size + 999) // 1_000 if observed else None


def verify_scripts(node, checks):
    scripts = node.rpc("verifyscript", checks, False, 5000)
    names = [row["result"] for row in scripts]
    if len(names) != len(checks) or any(name not in ("ok", "error", "timeout", "skipped") for name in names):
        raise ValueError("testnet node returned unexpected input Script results")
    if "error" in names:
        status = "rejected"
    elif all(name == "ok" for name in names):
        status = "verified"
    else:
        status = "timeout"
    return status, scripts
