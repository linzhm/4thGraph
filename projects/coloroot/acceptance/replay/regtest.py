"""Mine a ColorRoot demo on a fresh, isolated BSV regtest node."""

from dataclasses import dataclass
from decimal import Decimal

from fourthgraph.benchmark.admission import submit_and_mine
from fourthgraph.benchmark.validation import Node, RPCError
from projects.coloroot.protocol.spend import UTXO
from fourthgraph.bsv.transaction import Outpoint, Output, Transaction, hash256


class RegtestAdmissionError(ValueError):
    def __init__(self, report):
        self.report = {"scope": "isolated-regtest", "mined": False, **report}
        stage = report.get("stage", "mining")
        detail = report.get("rpc_message", "transaction did not enter an active block")
        code = f" ({report['rpc_code']})" if "rpc_code" in report else ""
        super().__init__(f"regtest {stage}{code}: {detail}")


@dataclass(frozen=True)
class _Confirmed:
    tx: Transaction
    block_hash: str
    height: int


def verify_inclusion(tx: Transaction, evidence: dict) -> None:
    """Check the recorded txid, raw header and Merkle branch independently of RPC."""
    header = bytes.fromhex(evidence["header"])
    if len(header) != 80 or hash256(header)[::-1].hex() != evidence["block_hash"]:
        raise ValueError("incorrect inclusion block header")
    current = tx.txid_wire()
    if current[::-1].hex() != evidence["txid"]:
        raise ValueError("inclusion evidence commits to a different transaction")
    position, width = evidence["index"], evidence["leaf_count"]
    if type(position) is not int or type(width) is not int or not 0 <= position < width:
        raise ValueError("invalid transaction position in the block")
    for item in evidence["siblings"]:
        sibling = bytes.fromhex(item)
        if width <= 1 or len(sibling) != 32 or ((position ^ 1) >= width) != (sibling == current):
            raise ValueError("invalid or mutated transaction Merkle branch")
        current = hash256(sibling + current if position & 1 else current + sibling)
        position //= 2
        width = (width + 1) // 2
    if width != 1 or current != header[36:68]:
        raise ValueError("transaction Merkle branch does not reach the block header")


def _inclusion_path(tx: Transaction, txids: list[str]) -> dict:
    if len(set(txids)) != len(txids):
        raise ValueError("block has duplicate transaction ids")
    layer = [bytes.fromhex(txid)[::-1] for txid in txids]
    if any(len(item) != 32 for item in layer) or tx.txid_wire() not in layer:
        raise ValueError("block does not contain the submitted transaction")
    index = position = layer.index(tx.txid_wire())
    siblings = []
    while len(layer) > 1:
        if len(layer) % 2:
            layer.append(layer[-1])
        siblings.append(layer[position ^ 1].hex())
        layer = [hash256(layer[i] + layer[i + 1]) for i in range(0, len(layer), 2)]
        position //= 2
    return {"index": index, "leaf_count": len(txids), "siblings": siblings}


class RegtestDemo:
    """Track only actual transactions mined via this demo's local node."""

    def __init__(self, node: Node):
        self.node = node
        self._confirmed: dict[bytes, _Confirmed] = {}
        self._spenders: dict[Outpoint, _Confirmed] = {}
        self._require_peerless()
        if self._tip()["height"] != 0 or node.call("getrawmempool", []):
            raise ValueError("run the demo on a fresh regtest node with an empty mempool")

    def _require_peerless(self):
        if self.node.call("getconnectioncount", []) != 0:
            raise ValueError("ColorRoot demo requires a peerless regtest node")

    def _tip(self):
        chain = self.node.call("getblockchaininfo", [])
        if chain["chain"] != "regtest":
            raise ValueError("ColorRoot demo requires regtest")
        return {"height": chain["blocks"], "hash": chain["bestblockhash"]}

    def _active(self, record, tip):
        return (record.height <= tip["height"]
                and self.node.call("getblockhash", [record.height]) == record.block_hash)

    def fund(self, outputs: tuple[Output, ...], *, version: int = 2) -> tuple[Transaction, dict]:
        """Fund exact requested TxOuts from the isolated node wallet and mine them."""
        outputs = tuple(outputs)
        if not outputs:
            raise ValueError("at least one funding output is required")
        unsigned = Transaction((), outputs, version=version).serialize().hex()
        self._require_peerless()
        height = self._tip()["height"]
        if height < 101:
            self.node.call("generate", [101 - height])
        try:
            funded = self.node.call("fundrawtransaction", [unsigned, {
                "changePosition": len(outputs), "feeRate": 0.00002,
            }])
        except RPCError as error:
            raise RegtestAdmissionError({"stage": "wallet funding", "rpc_code": error.code,
                                         "rpc_message": error.message}) from error
        try:
            signed = self.node.call("signrawtransaction", [funded["hex"]])
        except RPCError as error:
            raise RegtestAdmissionError({"stage": "wallet signing", "rpc_code": error.code,
                                         "rpc_message": error.message}) from error
        if not signed["complete"]:
            raise RegtestAdmissionError({"stage": "wallet signing", "rpc_message": "wallet reported incomplete witnesses",
                                         "errors": signed.get("errors", [])})
        tx = Transaction.parse(bytes.fromhex(signed["hex"]))
        if (tx.version != version or tx.outputs[:len(outputs)] != outputs
                or funded["changepos"] not in (-1, len(outputs))
                or len(tx.outputs) != len(outputs) + (funded["changepos"] >= 0)):
            raise ValueError("wallet changed the requested funding outputs or transaction version")
        return tx, self.mine(tx)

    def mine(self, tx: Transaction, *, require_block: bool = True) -> dict:
        """Submit actual witness bytes, record node policy separately, and verify inclusion."""
        self._require_peerless()
        report = submit_and_mine(self.node, tx)
        report["scope"] = "isolated-regtest"
        report["raw"] = tx.serialize().hex()
        if not report["mined"]:
            report["stage"] = "mining" if report["mempool"] else "mempool admission"
            report["inclusion"] = {"status": "unavailable"}
            if require_block:
                raise RegtestAdmissionError(report)
            return report

        block_hash, height = report["block"], report["height"]
        record = _Confirmed(tx, block_hash, height)
        block = self.node.call("getblock", [block_hash])
        if block["height"] != height:
            raise ValueError("reported mining height differs from the block")
        proof = {"block_hash": block_hash, "height": height, "txid": tx.txid(),
                 "header": self.node.call("getblockheader", [block_hash, False]),
                 **_inclusion_path(tx, block["tx"])}
        verify_inclusion(tx, proof)
        tip = self._tip()
        if not self._active(record, tip) or self._tip() != tip:
            raise ValueError("mined transaction is not under a stable active tip")
        report["inclusion"] = {"status": "verified", "confirmations": tip["height"] - height + 1,
                               "tip": tip, **proof}
        self._confirmed[tx.txid_wire()] = record
        for txin in tx.inputs:
            self._spenders[Outpoint(txin.txid, txin.vout)] = record
        return report

    def previous(self, outpoint: Outpoint) -> UTXO:
        """Resolve a direct parent already mined via this demo, including spent outputs."""
        record = self._confirmed.get(outpoint.txid)
        if (record is None or type(outpoint.vout) is not int or not 0 <= outpoint.vout < len(record.tx.outputs)
                or not self._active(record, self._tip())):
            raise ValueError(f"no active parent output for {outpoint.text()}")
        return UTXO(record.tx, outpoint.vout)

    def parents(self, tx: Transaction) -> tuple[UTXO, ...]:
        return tuple(self.previous(Outpoint(item.txid, item.vout)) for item in tx.inputs)

    def observe(self, outpoint: Outpoint) -> dict:
        """Report the exact chain-only UTXO observation under a stable node tip."""
        if len(outpoint.txid) != 32 or type(outpoint.vout) is not int or not 0 <= outpoint.vout <= 0xffffffff:
            raise ValueError("invalid outpoint")
        tip = self._tip()
        result = self.node.call("gettxout", [outpoint.txid[::-1].hex(), outpoint.vout, False])
        report = {"scope": "regtest-chain-only", "outpoint": outpoint.text(), "status": "unknown"}
        if result is not None:
            record = self._confirmed.get(outpoint.txid)
            if record is not None:
                if outpoint.vout >= len(record.tx.outputs):
                    raise ValueError("node returned an index outside the recorded transaction")
                expected = record.tx.outputs[outpoint.vout]
                sats = Decimal(str(result["value"])) * 100_000_000
                if sats != expected.value or result["scriptPubKey"]["hex"] != expected.script.hex():
                    raise ValueError("node disagrees with the recorded previous output")
            if result["bestblock"] == tip["hash"]:
                report.update(status="unspent", confirmations=result["confirmations"])
        else:
            spender = self._spenders.get(outpoint)
            if spender is not None and self._active(spender, tip):
                report.update(status="spent", spending_txid=spender.tx.txid(), spending_height=spender.height)
        if self._tip() != tip:
            return {"scope": report["scope"], "outpoint": report["outpoint"], "status": "unknown",
                    "tip": None, "reason": "tip_changed"}
        return {**report, "tip": tip}
