"""Fund, mine and record receipts for the managed Demo-70 regtest fixture."""

from decimal import Decimal
import os
from pathlib import Path

from ecdsa import SECP256k1, SigningKey
from fourthgraph.bsv.transaction import Input, Output, Transaction
from regtest_mint import RpcFailure, sign_p2pkh
from regtest_support import Regtest
from shared.script import asm, push
from shared.transaction import Input as RegtestInput, Output as RegtestOutput, Transaction as RegtestTransaction
from spv_regtest import header_chain, included_packet


class ManagedRegtest:
    def __init__(self, anchor_sats, verifier_sats, *, verifier_outputs=4, signed_funding=False, verifier_funding_fee=2_000,
                 anchor_funding_fee=1_000, setup_fee=1_000):
        self.fixture = Regtest(os.environ["REGTEST_URL"], Path(os.environ["REGTEST_COOKIE"]))
        self.rpc = self.fixture.node
        if self.rpc.call("getconnectioncount") or self.rpc.call("getblockcount"):
            raise ValueError("use a fresh peerless BSV regtest for the managed demo")
        coinbase = self.rpc.fund(self.fixture.address)
        allocations = (anchor_sats + anchor_funding_fee, *((verifier_sats + verifier_funding_fee,) * verifier_outputs))
        reserve = coinbase.outputs[0].value - sum(allocations) - setup_fee
        if reserve <= 0:
            raise ValueError("regtest subsidy is insufficient for the demo")
        allocation_lock = coinbase.outputs[0].script if signed_funding else asm("OP_1")
        outputs = tuple(RegtestOutput(value, allocation_lock) for value in allocations)
        outputs += (RegtestOutput(reserve, coinbase.outputs[0].script),
                    RegtestOutput(0, asm("OP_0 OP_RETURN") + push(b"SPV Token Demo-70 managed regtest")))
        funding = RegtestTransaction((RegtestInput(coinbase.txid_wire(), 0),), outputs)
        key = SigningKey.from_secret_exponent(11, curve=SECP256k1)
        self.funding_key = key if signed_funding else None
        self.capital = self.fixture.include("setup", sign_p2pkh(funding, coinbase, 0, key), (coinbase,))
        self.fixture.evidence["transactions"]["setup"]["fee_satoshis"] = setup_fee
        self.funding = {}
        self.labels = {self.capital.txid(): "setup"}
        self.rejections = {}

    @staticmethod
    def node_wire(transaction):
        return RegtestTransaction.parse(transaction.serialize())

    def include(self, name, transaction, parents, *, height=None):
        self.fixture.include(name, self.node_wire(transaction), tuple(map(self.node_wire, parents)))
        evidence = self.fixture.evidence["transactions"][name]
        if height is not None and evidence["height"] != height:
            raise ValueError("mined block height does not match the verified transaction context")
        self.labels[transaction.txid()] = name
        total = sum(parent.outputs[txin.vout].value for parent, txin in zip(parents, transaction.inputs, strict=True))
        evidence["fee_satoshis"] = total - sum(o.value for o in transaction.outputs)
        return transaction

    def fund_output(self, name, slot, output):
        tx = Transaction((Input(self.capital.txid_wire(), slot),), (output,))
        if self.funding_key is not None:
            signed = sign_p2pkh(self.node_wire(tx), self.capital, slot, self.funding_key)
            tx = Transaction.parse(signed.serialize())
        return self.include(name, tx, (self.capital,))

    def anchor(self, output):
        return self.fund_output("issuance-anchor", 0, output)

    def fund_verifier(self, slot, script, value):
        if slot not in self.funding:
            self.funding[slot] = self.fund_output(f"proof-funding-{slot}", slot, Output(value, script))
        return self.funding[slot]

    def context(self, parents):
        heights = [self.fixture.evidence["transactions"][self.labels[parent.txid()]]["height"] for parent in parents]
        return self.rpc.call("getblockcount") + 1, heights

    def reject(self, name, transaction):
        try:
            self.rpc.submit(self.node_wire(transaction))
        except RpcFailure as failure:
            if failure.code != -26 or "script-verify-flag-failed" not in str(failure):
                raise
            self.rejections[name] = str(failure)
        else:
            raise ValueError(f"regtest accepted the forbidden spend {name}")

    def inclusion(self, transaction, chain):
        packet = included_packet(self.fixture, self.labels[transaction.txid()], self.node_wire(transaction))
        return packet.open(chain)[1], packet.inclusion

    def wallet_view(self, transaction, vout, *, spender=None):
        chain = header_chain(self.rpc)
        tip = self.rpc.call("getbestblockhash")
        if self.rpc.call("getblockheader", tip, False) != chain.headers[-1].hex():
            raise ValueError("regtest tip changed while collecting wallet evidence")
        _, inclusion = self.inclusion(transaction, chain)
        source = "peerless-bsv-regtest-rpc"
        view = {"network": "regtest", "headers": [header.hex() for header in chain.headers], "tip_hash": tip,
                "proof": {"block_hash": inclusion.block_hash()[::-1].hex(), "index": inclusion.index,
                          "leaf_count": inclusion.leaf_count, "siblings": [item.hex() for item in inclusion.siblings]},
                "observation_source": source}
        outpoint = f"{transaction.txid()}:{vout}"
        output = transaction.outputs[vout]
        row = self.rpc.call("gettxout", transaction.txid(), vout, True)
        if row is not None:
            if (row["bestblock"] != tip or Decimal(str(row["value"])) * 100_000_000 != output.value
                    or row["scriptPubKey"]["hex"] != output.script.hex() or spender is not None):
                raise ValueError("invalid regtest unspent observation")
            status, evidence = "unspent", f"gettxout/{tip}/{outpoint}"
        elif spender is not None:
            self.inclusion(spender, chain)
            if not any(i.txid == transaction.txid_wire() and i.vout == vout for i in spender.inputs):
                raise ValueError("the recorded spender does not consume the wallet outpoint")
            status, evidence = "spent", f"included-spend/{spender.txid()}"
        else:
            status = evidence = None
        if status is not None:
            view["observation"] = {"network": "regtest", "source": source, "tip_hash": tip,
                                   "outpoint": outpoint, "evidence_id": evidence, "status": status}
        if self.rpc.call("getbestblockhash") != tip:
            raise ValueError("regtest tip changed during the wallet observation")
        return view
