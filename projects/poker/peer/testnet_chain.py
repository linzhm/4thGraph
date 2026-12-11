"""BSV Testnet evidence through an injected RPC with no wallet or transport."""

from dataclasses import dataclass
from decimal import Context, Decimal, Inexact, InvalidOperation
import re
from typing import Callable, Iterable

from fourthgraph.bsv.transaction import MAX_MONEY, Outpoint, Output, Transaction


TESTNET_NAME = "bsv-testnet"
TESTNET_GENESIS = "000000000933ea01ad0ee984209779baaec3ced90fa3f408719526f8d77f4943"
TESTNET_GENESIS_ACTIVATION_HEIGHT = 1_344_302
_MAX_HEIGHT = 2**32 - 1


class TestnetChainError(ValueError):
    """The supplied response did not establish the requested Testnet fact."""


def _require(condition, reason):
    if not condition:
        raise TestnetChainError(reason)


def _hash256_text(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _positive_int(value):
    return type(value) is int and value > 0


@dataclass(frozen=True)
class TestnetCheckpoint:
    height: int
    hash: str

    def __post_init__(self):
        _require(type(self.height) is int and TESTNET_GENESIS_ACTIVATION_HEIGHT <= self.height <= _MAX_HEIGHT
                 and _hash256_text(self.hash)
                 and self.hash not in (TESTNET_GENESIS, "0" * 64), "invalid Testnet checkpoint")

    def network(self):
        return {"name": TESTNET_NAME, "genesis": TESTNET_GENESIS,
                "checkpoint": {"height": self.height, "hash": self.hash}}

    @classmethod
    def from_network(cls, network):
        _require(isinstance(network, dict) and network.keys() == {"name", "genesis", "checkpoint"}
                 and network["name"] == TESTNET_NAME and network["genesis"] == TESTNET_GENESIS,
                 "invalid BSV Testnet identity")
        checkpoint = network["checkpoint"]
        _require(isinstance(checkpoint, dict) and checkpoint.keys() == {"height", "hash"},
                 "invalid Testnet checkpoint")
        return cls(checkpoint["height"], checkpoint["hash"])


@dataclass(frozen=True)
class SubmittedSpend:
    txid: str


@dataclass(frozen=True)
class ConfirmedSpend:
    txid: str
    transaction: Transaction
    block_hash: str
    height: int


@dataclass(frozen=True)
class ConfirmedCoin:
    outpoint: Outpoint
    parent: ConfirmedSpend
    output: Output


@dataclass(frozen=True)
class NodeStatus:
    height: int
    headers: int
    best_block_hash: str
    verification_progress: Decimal
    max_tx_bytes: int
    max_script_bytes: int
    mempool_min_sat_per_kb: int
    relay_min_sat_per_kb: int
    mining_min_sat_per_kb: int

    @property
    def headers_caught_up(self):
        return self.height == self.headers


@dataclass(frozen=True)
class MempoolObservation:
    txid: str
    tx_bytes: int
    fee_sats: int


@dataclass(frozen=True)
class SpendPreflight:
    txid: str
    tx_bytes: int
    largest_script_bytes: int
    fee_sats: int
    required_fee_sats: int
    node: NodeStatus


def _satoshis(value, reason):
    try:
        amount = Decimal(str(value))
        exact = Context(prec=24, traps=[Inexact, InvalidOperation])
        satoshis = amount.quantize(Decimal("0.00000001"), context=exact).scaleb(8, context=exact)
    except (Inexact, InvalidOperation) as error:
        raise TestnetChainError(reason) from error
    _require(satoshis.is_finite() and 0 <= satoshis <= MAX_MONEY, reason)
    return int(satoshis)


def _progress(value):
    try:
        progress = Decimal(str(value))
    except InvalidOperation as error:
        raise TestnetChainError("invalid Testnet verification progress") from error
    _require(progress.is_finite() and 0 <= progress <= 1, "invalid Testnet verification progress")
    return progress


def _read_output(response):
    try:
        amount = response["value"]
        script = bytes.fromhex(response["scriptPubKey"]["hex"])
    except (KeyError, TypeError, ValueError) as error:
        raise TestnetChainError("invalid Testnet output amount or script") from error
    return Output(_satoshis(amount, "invalid Testnet output amount"), script)


class TestnetChain:
    """RPC is a callable receiving a method and positional RPC parameters."""

    def __init__(self, rpc: Callable, checkpoint: TestnetCheckpoint):
        _require(isinstance(checkpoint, TestnetCheckpoint), "a pinned Testnet checkpoint is required")
        self.checkpoint = checkpoint
        self._rpc = rpc
        self._check_network()

    def _check_network(self):
        info = self._rpc("getblockchaininfo")
        _require(isinstance(info, dict) and info.get("chain") == "test", "RPC must be on Testnet")
        _require(self._rpc("getblockhash", 0) == TESTNET_GENESIS, "RPC has a different Testnet genesis")
        _require(self._rpc("getblockhash", self.checkpoint.height) == self.checkpoint.hash,
                 "Testnet checkpoint is out of sync or differs")
        return info

    def node_status(self) -> NodeStatus:
        """Read the active tip, local header progress and advertised standalone policy."""
        info = self._check_network()
        height, headers, block_hash = (info.get(name) for name in ("blocks", "headers", "bestblockhash"))
        _require(type(height) is int and type(headers) is int and self.checkpoint.height <= height <= headers <= _MAX_HEIGHT
                 and _hash256_text(block_hash) and self._rpc("getblockhash", height) == block_hash,
                 "invalid or inactive Testnet tip")
        progress = _progress(info.get("verificationprogress"))
        settings = self._rpc("getsettings")
        mempool = self._rpc("getmempoolinfo")
        network = self._rpc("getnetworkinfo")
        _require(all(isinstance(item, dict) for item in (settings, mempool, network)), "missing Testnet policy responses")
        tx_limit, script_limit = (settings.get(name) for name in ("maxtxsizepolicy", "maxscriptsizepolicy"))
        _require(_positive_int(tx_limit) and _positive_int(script_limit), "missing or invalid Testnet size ceilings")
        return NodeStatus(height, headers, block_hash, progress, tx_limit, script_limit,
                          _satoshis(mempool.get("mempoolminfee"), "invalid Testnet mempool fee rate"),
                          _satoshis(network.get("relayfee"), "invalid Testnet relay fee rate"),
                          _satoshis(settings.get("minminingtxfee"), "invalid Testnet mining fee rate"))

    def mempool_entry(self, txid: str) -> MempoolObservation:
        """Observe this node's mempool, allowing RPC absence and errors to propagate."""
        _require(_hash256_text(txid), "invalid Testnet transaction ID")
        self._check_network()
        row = self._rpc("getmempoolentry", txid)
        _require(isinstance(row, dict) and _positive_int(row.get("size")), "invalid Testnet mempool entry")
        return MempoolObservation(txid, row["size"], _satoshis(row.get("fee"), "invalid Testnet mempool fee"))

    def _confirm(self, txid):
        _require(_hash256_text(txid), "invalid Testnet transaction ID")
        entry = self._rpc("getrawtransaction", txid, 1)
        _require(isinstance(entry, dict) and entry.get("txid") == txid, "RPC returned a different transaction")
        try:
            tx = Transaction.parse(bytes.fromhex(entry["hex"]))
        except (KeyError, TypeError, ValueError) as error:
            raise TestnetChainError("invalid raw Testnet transaction") from error
        _require(tx.txid() == txid, "raw Testnet transaction ID differs")
        block_hash = entry.get("blockhash")
        _require(_hash256_text(block_hash) and _positive_int(entry.get("confirmations")),
                 "Testnet transaction has no active confirmation")
        block = self._rpc("getblock", block_hash, 1)
        _require(isinstance(block, dict) and block.get("hash") == block_hash and _positive_int(block.get("height"))
                 and block["height"] <= _MAX_HEIGHT and _positive_int(block.get("confirmations")),
                 "Testnet block has no active confirmation")
        height = block["height"]
        _require(isinstance(block.get("tx"), list) and txid in block["tx"], "transaction is absent from its Testnet block")
        _require(self._rpc("getblockhash", height) == block_hash, "Testnet block is not on the active chain")
        return ConfirmedSpend(txid, tx, block_hash, height)

    def confirm(self, txid: str) -> ConfirmedSpend:
        self._check_network()
        return self._confirm(txid)

    def _unspent(self, outpoint, parent):
        _require(type(outpoint.vout) is int and 0 <= outpoint.vout < len(parent.transaction.outputs),
                 "Testnet parent does not contain the requested output")
        row = self._rpc("gettxout", parent.txid, outpoint.vout, True)
        _require(isinstance(row, dict) and _positive_int(row.get("confirmations")),
                 "Testnet output is spent or unconfirmed")
        output = parent.transaction.outputs[outpoint.vout]
        _require(_read_output(row) == output, "Testnet UTXO differs from its confirmed parent output")
        return ConfirmedCoin(outpoint, parent, output)

    def unspent(self, outpoint: Outpoint) -> ConfirmedCoin:
        parent = self.confirm(outpoint.txid[::-1].hex())
        return self._unspent(outpoint, parent)

    def _live_parents(self, transaction):
        inputs = tuple(Outpoint(item.txid, item.vout) for item in transaction.inputs)
        _require(inputs and transaction.outputs and len(set(inputs)) == len(inputs),
                 "invalid or duplicated Testnet transaction inputs")
        parents = {}
        for outpoint in inputs:
            if outpoint.txid not in parents:
                parents[outpoint.txid] = self._confirm(outpoint.txid[::-1].hex())
            self._unspent(outpoint, parents[outpoint.txid])
        return parents

    def script_context(self, transaction: Transaction, parents: Iterable[Transaction], activation_height: int):
        """Return the current chain context for PokerV1.verify_completed."""
        _require(_positive_int(activation_height) and activation_height <= _MAX_HEIGHT,
                 "invalid Testnet Script activation height")
        self._check_network()
        observed = self._live_parents(transaction)
        supplied = tuple(parents)
        by_hash = {parent.txid_wire(): parent for parent in supplied}
        _require(len(by_hash) == len(supplied) and by_hash == {txid: row.transaction for txid, row in observed.items()},
                 "supplied parents differ from confirmed Testnet transactions")
        tip = self._rpc("getblockcount")
        _require(type(tip) is int and self.checkpoint.height <= tip < _MAX_HEIGHT
                 and all(row.height <= tip for row in observed.values()), "invalid Testnet tip height")
        return {"parents": tuple((row.transaction, row.height) for row in observed.values()),
                "spend_height": tip + 1, "activation_height": activation_height}

    def preflight(self, transaction: Transaction, *, expected_fee_sats: int,
                  minimum_verification_progress: Decimal | None = None) -> SpendPreflight:
        """Check the approved fee and reported policy for an unchanged signed transaction."""
        _require(type(expected_fee_sats) is int and 0 <= expected_fee_sats <= MAX_MONEY,
                 "expected Testnet fee must be integer satoshis")
        node = self.node_status()
        _require(node.headers_caught_up, "Testnet node has not caught up to its headers")
        if minimum_verification_progress is not None:
            _require(node.verification_progress >= _progress(minimum_verification_progress),
                     "Testnet node is below the requested verification progress")
        parents = self._live_parents(transaction)
        _require(all(parent.height <= node.height for parent in parents.values())
                 and self._rpc("getblockcount") == node.height
                 and self._rpc("getblockhash", node.height) == node.best_block_hash,
                 "Testnet tip changed during preflight")

        previous = tuple(parents[item.txid].transaction.outputs[item.vout] for item in transaction.inputs)
        input_sats = sum(output.value for output in previous)
        output_sats = sum(output.value for output in transaction.outputs)
        _require(0 <= output_sats <= input_sats <= MAX_MONEY, "invalid Testnet transaction value balance")
        fee = input_sats - output_sats
        _require(fee == expected_fee_sats, "Testnet transaction fee differs from the expected amount")

        tx_bytes = len(transaction.serialize())
        largest_script_bytes = max(len(item.script) for item in (*transaction.inputs, *transaction.outputs, *previous))
        _require(tx_bytes <= node.max_tx_bytes, "transaction exceeds the Testnet node size ceiling")
        _require(largest_script_bytes <= node.max_script_bytes, "transaction or parent exceeds the Testnet node script ceiling")
        rate = max(node.mempool_min_sat_per_kb, node.relay_min_sat_per_kb, node.mining_min_sat_per_kb)
        # BSV's CFeeRate rounds down for a byte count and charges a minimum satoshi for a positive rate.
        required_fee = max(1, rate * tx_bytes // 1000) if rate else 0
        _require(fee >= required_fee, "transaction fee is below the Testnet node standalone fee floor")
        return SpendPreflight(transaction.txid(), tx_bytes, largest_script_bytes, fee, required_fee, node)

    def submit(self, transaction: Transaction) -> SubmittedSpend:
        """Record a matching returned txid. An RPC error may leave an unknown outcome."""
        self._check_network()
        self._live_parents(transaction)
        self._check_network()
        txid = transaction.txid()
        _require(self._rpc("sendrawtransaction", transaction.serialize().hex()) == txid,
                 "Testnet RPC did not return the submitted transaction ID")
        return SubmittedSpend(txid)

    def confirm_payouts(self, txid: str, expected_outputs: Iterable[Output]) -> ConfirmedSpend:
        confirmed = self.confirm(txid)
        _require(confirmed.transaction.outputs == tuple(expected_outputs), "confirmed Testnet outputs differ from expected payouts")
        return confirmed
