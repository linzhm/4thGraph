"""Fund and run only the positive split fixtures on a fresh, isolated BSV 1.2.3 node."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from fourthgraph.benchmark.validation import Node, RPCError
from fourthgraph.bsv.transaction import Transaction, hash256

from run_split import main


PIN = "70b36ab04b1bdd5712e58cf43957e21f6d02dd890f0cce6d0acae16e97783610"


def run(node, mine_change):
    assert node.call("getconnectioncount", []) == 0 and node.call("getblockcount", []) == 0
    node.call("generate", [101])
    funded = {}

    def confirm(tx):
        assert node.call("sendrawtransaction", [tx.serialize().hex()]) == tx.txid()
        assert tx.txid() in node.call("getrawmempool", [])
        block_id, = node.call("generate", [1])
        block = node.call("getblock", [block_id])
        assert len(block["tx"]) == 2 and block["tx"][1] == tx.txid()
        header = bytes.fromhex(node.call("getblockheader", [block_id, False]))
        assert hash256(header)[::-1].hex() == block_id
        assert header[36:68] == hash256(bytes.fromhex(block["tx"][0])[::-1] + tx.txid_wire())
        assert bytes.fromhex(node.call("getblock", [block_id, False])).endswith(tx.serialize())
        result = {"block": block_id, "height": block["height"], "header": header.hex(),
                  "coinbase_txid": block["tx"][0], "signed_bytes_and_merkle_checked": True}
        funded[tx.txid()] = {"txid": tx.txid(), "bytes": len(tx.serialize()), **result}
        return result

    def seed(label, *outputs):
        funded_tx = node.call("fundrawtransaction", [Transaction((), outputs).serialize().hex(),
                                                     {"changePosition": len(outputs), "feeRate": 0.00002}])
        signed = node.call("signrawtransaction", [funded_tx["hex"]])
        assert signed["complete"], label
        tx = Transaction.parse(bytes.fromhex(signed["hex"]))
        assert tx.outputs[:len(outputs)] == outputs, label
        confirm(tx)
        return tx

    def spend(tx, parents, mine):
        height = node.call("getblockcount", []) + 1
        heights = []
        for txin, parent in zip(tx.inputs, parents, strict=True):
            assert txin.txid == parent.txid_wire()
            utxo = node.call("gettxout", [parent.txid(), txin.vout, False])
            assert utxo and utxo["scriptPubKey"]["hex"] == parent.outputs[txin.vout].script.hex()
            heights.append(funded[parent.txid()]["height"])
        checks = node.verdicts(tx, parents, spend_height=height, activation_height=2,
                               utxo_heights=heights, timeout_us=100_000)
        assert len(checks) == len(tx.inputs) and all(checks), checks
        row = {"verifyscript_by_vin": checks, "mined": mine}
        if mine:
            row.update(confirm(tx))
            assert all(node.call("gettxout", [p.txid(), vin.vout, False]) is None
                       for p, vin in zip(parents, tx.inputs, strict=True))
            assert all(node.call("gettxout", [tx.txid(), index, False]) is not None
                       for index in range(len(tx.outputs)))
            row["utxo_transition_checked_at_tip"] = True
        return row

    report = main(seed, spend, mine_change)
    assert node.call("getconnectioncount", []) == 0
    report.update(node_binary_sha256=PIN, node_version=node.version, peers=0,
                  funding_and_mined_transactions=list(funded.values()))
    return report


def with_isolated_node(binary, scenario, extra_settings=()):
    assert sha256(binary.read_bytes()).hexdigest() == PIN
    with TemporaryDirectory(prefix="spv-assertion-split-") as directory:
        datadir = Path(directory)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cmd = [str(binary.resolve()), "-regtest", "-server", "-rpcbind=127.0.0.1",
               f"-rpcport={port}", f"-datadir={datadir}", "-listen=0", "-connect=0", "-dnsseed=0",
               "-discover=0", "-genesisactivationheight=1", "-chronicleactivationheight=2",
               "-excessiveblocksize=1000000000", "-maxstackmemoryusageconsensus=100000000",
               "-blockmaxsize=64000000", "-minminingtxfee=0.00000010", "-printtoconsole",
               "-maxscriptsizepolicy=32000000", *extra_settings]
        log_path = datadir / "node.log"
        with log_path.open("w") as log, subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT) as proc:
            try:
                deadline = monotonic() + 20
                while monotonic() < deadline and proc.poll() is None:
                    try:
                        node = Node(f"http://127.0.0.1:{port}", datadir / "regtest/.cookie")
                        break
                    except OSError:
                        sleep(0.1)
                    except RPCError as error:
                        if error.code != -28:
                            raise
                        sleep(0.1)
                else:
                    raise RuntimeError(log_path.read_text()[-1600:])
                return scenario(node)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("node", type=Path)
    parser.add_argument("--mine-no-change", action="store_true")
    args = parser.parse_args()
    print(json.dumps(with_isolated_node(args.node, lambda node: run(node, not args.mine_no_change)), indent=2))
