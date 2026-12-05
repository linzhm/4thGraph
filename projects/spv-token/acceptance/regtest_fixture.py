"""Run the same signed fixture on the existing isolated-node launcher."""

from decimal import Decimal
import os

from fourthgraph.benchmark.admission import submit_and_mine
from fourthgraph.benchmark.validation import Node
from fourthgraph.bsv.transaction import Transaction, hash256

from lifecycle_profile import require


class Regtest:
    network = "bsv-regtest"
    source = "peerless BSV Node 1.2.3 gettxout at block tip"
    scope = "mined in an isolated BSV regtest and observed at its adopted tip"

    def __init__(self):
        require(os.environ.get("SCRIPT_LAB_REGTEST_PROFILE") == "default"
                and os.environ.get("SCRIPT_LAB_CHRONICLE_HEIGHT") == "2",
                "use tools/verify_node.sh --profile default with Chronicle height 2")
        self.node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
        require(self.node.call("getconnectioncount", []) == 0 and self.node.call("getblockcount", []) == 0,
                "use a fresh peerless regtest node")
        self.proofs = {}

    def fund(self, outputs):
        self.node.call("generate", [101])
        unsigned = Transaction((), outputs)
        funded = self.node.call("fundrawtransaction", [
            unsigned.serialize().hex(), {"changePosition": len(outputs), "feeRate": 0.00002},
        ])
        signed = self.node.call("signrawtransaction", [funded["hex"]])
        require(signed["complete"], "could not sign isolated bootstrap")
        tx = Transaction.parse(bytes.fromhex(signed["hex"]))
        require(tx.outputs[:len(outputs)] == outputs, "regtest wallet changed bootstrap outputs")
        return tx, self.admit(tx)

    def admit(self, tx):
        require(self.node.call("getconnectioncount", []) == 0, "regtest is no longer peerless")
        result = submit_and_mine(self.node, tx)
        require(result["mined"], f"regtest rejected fixture transaction {result}")
        return result

    def header(self, tx, admission, chain):
        block_hash = admission["block"]
        raw = bytes.fromhex(self.node.call("getblockheader", [block_hash, False]))
        txids = self.node.call("getblock", [block_hash])["tx"]
        require(len(txids) == 2 and txids[1] == tx.txid() and hash256(raw)[::-1].hex() == block_hash,
                "isolated fixture requires one payment alongside the coinbase")
        self.proofs[tx.txid_wire()] = chain.MerkleProof(
            hash256(raw), 1, 2, (bytes.fromhex(txids[0])[::-1],),
        )
        return raw

    def observe(self, coin, tip, expected):
        txid = coin.outpoint.txid[::-1].hex()
        reply = self.node.call("gettxout", [txid, coin.vout, False])
        require(self.node.call("getbestblockhash", []) == tip[::-1].hex()
                and (reply is None or reply["bestblock"] == tip[::-1].hex()),
                "regtest outpoint observation tip moved")
        if reply is not None:
            require(reply["scriptPubKey"]["hex"] == coin.output.script.hex()
                    and Decimal(str(reply["value"])) * 100_000_000 == coin.output.value,
                    "regtest observation does not match the exact output")
        status = "spent" if reply is None else "unspent"
        require(status == expected, f"unexpected regtest outpoint state for {coin.outpoint.text()}")
        return status
