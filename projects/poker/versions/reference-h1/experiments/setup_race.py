#!/usr/bin/env python3
"""Observe pre-signed Activate/CancelSetup spends on a fresh, isolated SV Node."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from hashlib import new, sha256
import json
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

IMAGE = "docker.io/bitcoinsv/bitcoin-sv@sha256:d96fe4786a00e5fc10bc9e0e76a6006376f9472d4eb74d07e4c1e0d019493d33"
FLAGS = [
    "-regtest", "-server", "-datadir=/data", "-rpcbind=127.0.0.1",
    "-disablewallet", "-txindex=1", "-persistmempool=0", "-dbcache=64",
    "-listen=0", "-connect=0", "-dnsseed=0", "-discover=0",
    "-minminingtxfee=0.000005", "-genesisactivationheight=1",
    "-chronicleactivationheight=2", "-excessiveblocksize=1000000000",
    "-maxstackmemoryusageconsensus=100000000", "-printtoconsole",
]
ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
SIGHASH_ALL_FORKID = 0x41
SATOSHIS = 100_000_000
LOCKED = 100_000
FEE = 1_000
BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def check(condition, message):
    if not condition:
        raise ValueError(message)


def run(*args, check=True, stdin=None):
    return subprocess.run(args, input=stdin, check=check, text=True, capture_output=True, timeout=55)


@contextmanager
def isolated_node(*extra_flags):
    flags = FLAGS + list(extra_flags)
    name = f"mosaic-poker-regtest-{uuid4().hex[:10]}"
    with TemporaryDirectory(prefix="mosaic-poker-chain-") as directory:
        run("container", "run", "--platform", "linux/amd64", "--cpus", "2",
            "--memory", "1G", "--detach", "--rm", "--name", name, "--network", "none",
            "--volume", f"{directory}:/data", "--entrypoint", "/usr/local/bin/bitcoind",
            IMAGE, *flags)

        def rpc(method, *args, raw=None, observe=False):
            invocation = ["container", "exec"]
            if raw is not None:
                invocation.append("--interactive")
            invocation += [name, "bitcoin-cli", "-regtest", "-datadir=/data"]
            if raw is not None:
                invocation.append("-stdin")
            start = time.monotonic()
            result = run(*invocation, method, *(str(arg) for arg in args),
                         check=False, stdin=None if raw is None else raw + "\n")
            if observe:
                return {"rpc_ok": result.returncode == 0, "response": (result.stdout or result.stderr).strip(),
                        "rpc_ms": round((time.monotonic() - start) * 1000, 3)}
            result.check_returncode()
            try:
                return json.loads(result.stdout, parse_float=Decimal)
            except ValueError:
                return result.stdout.strip()

        try:
            for _ in range(30):
                result = rpc("getblockchaininfo", observe=True)
                if result["rpc_ok"]:
                    check(json.loads(result["response"])["chain"] == "regtest", "wrong network")
                    break
                time.sleep(0.3)
            else:
                raise RuntimeError(result)
            version = run("container", "exec", name, "bitcoind", "--version").stdout.splitlines()[0]
            binary = run("container", "exec", name, "sha256sum", "/usr/local/bin/bitcoind").stdout.split()[0]
            yield rpc, {"version": version, "binary_sha256": binary, "image": IMAGE,
                        "flags": flags, "network": "regtest", "container": name}
        finally:
            run("container", "stop", name)


def h256(data):
    return sha256(sha256(data).digest()).digest()


def sized(data):
    length = len(data)
    if length < 253:
        return bytes([length]) + data
    if length <= 0xFFFF:
        return b"\xfd" + struct.pack("<H", length) + data
    return b"\xfe" + struct.pack("<I", length) + data


def pubkey(key):
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint)


def pk_hash(key):
    return new("ripemd160", sha256(pubkey(key)).digest()).digest()


def p2pkh(key):
    return bytes.fromhex("76a914") + pk_hash(key) + bytes.fromhex("88ac")


def address(key):
    payload = b"\x6f" + pk_hash(key)
    number = int.from_bytes(payload + h256(payload)[:4], "big")
    result = ""
    while number:
        number, digit = divmod(number, 58)
        result = BASE58[digit] + result
    return result


def signature(key, digest):
    der = key.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
    r, s = utils.decode_dss_signature(der)
    return sized(utils.encode_dss_signature(r, min(s, ORDER - s)) + bytes([SIGHASH_ALL_FORKID]))


@dataclass(frozen=True)
class Spend:
    parent: str
    index: int
    amount: int
    locking: bytes
    outputs: tuple
    locktime: int = 0
    sequence: int = 0xFFFFFFFF

    def components(self):
        previous = bytes.fromhex(self.parent)[::-1] + struct.pack("<I", self.index)
        sequence = struct.pack("<I", self.sequence)
        outputs = b"".join(struct.pack("<Q", amount) + sized(script) for amount, script in self.outputs)
        return previous, sequence, outputs

    def digest(self):
        previous, sequence, outputs = self.components()
        preimage = (struct.pack("<I", 2) + h256(previous) + h256(sequence) + previous +
                    sized(self.locking) + struct.pack("<Q", self.amount) + sequence +
                    h256(outputs) + struct.pack("<II", self.locktime, SIGHASH_ALL_FORKID))
        return h256(preimage)

    def serialize(self, unlocking):
        previous, sequence, outputs = self.components()
        return (struct.pack("<I", 2) + b"\x01" + previous + sized(unlocking) + sequence +
                bytes([len(self.outputs)]) + outputs + struct.pack("<I", self.locktime))

    def entry(self, unlocking):
        raw = self.serialize(unlocking)
        return {"txid": h256(raw)[::-1].hex(), "raw": raw.hex(), "bytes": len(raw),
                "locktime": self.locktime, "sequence": self.sequence}


def run_race(rpc, node):
    mint, alice, bob = [ec.generate_private_key(ec.SECP256K1()) for _ in range(3)]
    miner = address(mint)
    report = {"node": node, "profile": "poker-setup-presigned-sha256-fixture-v1",
              "cases": {}, "fee_satoshis_per_spend": FEE}

    def mine(count=1):
        return [rpc("getblock", block_hash, 1) for block_hash in rpc("generatetoaddress", count, miner)]

    def submit(label, entry, reject=None):
        entry["submission_height"] = rpc("getblockcount")
        observation = rpc("sendrawtransaction", raw=entry["raw"], observe=True)
        report["cases"][label] = {**entry, **observation}
        if reject:
            check(not observation["rpc_ok"] and reject in observation["response"], (label, observation))
        else:
            check(observation["response"] == entry["txid"] and observation["rpc_ok"], (label, observation))

    def included(label, block):
        entry = report["cases"][label]
        check(entry["txid"] in block["tx"], (label, block["height"], block["tx"]))
        entry["confirmed"] = {"height": block["height"], "block": block["hash"],
                              "merkle_root": block["merkleroot"]}
        tx = rpc("getrawtransaction", entry["txid"], 1)
        entry["outputs"] = [{"vout": item["n"], "amount_satoshis": int(item["value"] * SATOSHIS),
                             "script": item["scriptPubKey"]["hex"]} for item in tx["vout"]]

    first, second, *_ = rpc("generatetoaddress", 101, miner)
    coinbase = rpc("getblock", first, 1)["tx"][0]
    parent = rpc("getrawtransaction", coinbase, 1)
    amount = int(parent["vout"][0]["value"] * SATOSHIS)
    report["mined_parent"] = {"txid": coinbase, "raw": parent["hex"], "block": first,
                              "amount_satoshis": amount}
    witnesses = [sha256(f"setup-test-only:{index}".encode()).digest() for index in range(5)]
    # IF SHA256 <commitment> EQUALVERIFY ENDIF <B> CHECKSIGVERIFY <A> CHECKSIG.
    locks = [bytes.fromhex("63a8") + sized(sha256(witness).digest()) + bytes.fromhex("8868") +
             sized(pubkey(bob)) + b"\xad" + sized(pubkey(alice)) + b"\xac" for witness in witnesses]
    report["setup_locks"] = [locking.hex() for locking in locks]
    report["verifier_sha256"] = [sha256(locking).hexdigest() for locking in locks]
    funding = Spend(coinbase, 0, amount, p2pkh(mint),
                    tuple((LOCKED, locking) for locking in locks) +
                    ((amount - len(locks) * LOCKED - FEE, p2pkh(mint)),))
    fund_entry = funding.entry(signature(mint, funding.digest()) + sized(pubkey(mint)))
    submit("fund", fund_entry)
    included("fund", mine()[0])
    check([out["amount_satoshis"] for out in report["cases"]["fund"]["outputs"][:5]] == [LOCKED] * 5,
          "incorrect funding output amounts")

    activation_height = 105
    refund_height = 108
    report["locktimes"] = {"activate": activation_height, "refund": refund_height}
    activations, refunds = [], []
    for index, (locking, witness) in enumerate(zip(locks, witnesses, strict=True)):
        args = (fund_entry["txid"], index, LOCKED, locking)
        activation = Spend(*args, ((LOCKED - FEE, p2pkh(bob)),), activation_height, 0xFFFFFFFE)
        refund = Spend(*args, ((55_000, p2pkh(alice)), (44_000, p2pkh(bob))), refund_height, 0xFFFFFFFE)
        activation_signature = signature(alice, activation.digest()) + signature(bob, activation.digest())
        refund_signature = signature(alice, refund.digest()) + signature(bob, refund.digest())
        activations.append(activation.entry(activation_signature + sized(witness) + b"\x51"))
        refunds.append(refund.entry(refund_signature + b"\x00"))
        if index == 1:
            wrong_witness = activation.entry(activation_signature + sized(bytes(32)) + b"\x51")
            changed_output = Spend(*args, ((LOCKED - FEE, p2pkh(alice)),), activation_height, 0xFFFFFFFE)
            wrong_output = changed_output.entry(activation_signature + sized(witness) + b"\x51")

    # All signer activity has ended. Everything below uses only the serialized spends.
    del alice, bob
    early = rpc("sendrawtransaction", raw=activations[0]["raw"], observe=True)
    report["cases"]["activate_before_locktime"] = {**activations[0], **early, "submission_height": 102}
    early_blocks = mine(3)
    check([block["height"] for block in early_blocks] == [103, 104, 105], "unexpected early heights")
    check(all(activations[0]["txid"] not in block["tx"] for block in early_blocks), "premature activation")
    report["cases"]["activate_before_locktime"]["blocks_without_activation"] = [
        {"height": block["height"], "hash": block["hash"]} for block in early_blocks
    ]
    # Use a separate untouched outpoint for negatives so the non-final pool cannot mask them.
    early_refund = rpc("sendrawtransaction", raw=refunds[3]["raw"], observe=True)
    report["cases"]["refund_before_locktime"] = {**refunds[3], **early_refund, "submission_height": 105}
    submit("activate_in_window", activations[4])
    middle_blocks = mine(3)
    included("activate_in_window", middle_blocks[0])
    check([block["height"] for block in middle_blocks] == [106, 107, 108], "unexpected middle heights")
    check(all(refunds[3]["txid"] not in block["tx"] for block in middle_blocks), "premature refund")
    report["cases"]["refund_before_locktime"]["blocks_without_refund"] = [
        {"height": block["height"], "hash": block["hash"]} for block in middle_blocks
    ]
    if activations[0]["txid"] in middle_blocks[0]["tx"]:
        included("activate_before_locktime", middle_blocks[0])

    submit("wrong_witness", wrong_witness, "EQUALVERIFY")
    submit("changed_output", wrong_output, "Script")
    submit("late_activate", activations[1])
    late_block = mine()[0]
    included("late_activate", late_block)
    if refunds[3]["txid"] in late_block["tx"]:
        included("refund_before_locktime", late_block)
    submit("refund_after_late_activate", refunds[1], "Missing inputs")
    submit("refund", refunds[2])
    included("refund", mine()[0])
    submit("activate_after_refund", activations[2], "Missing inputs")
    check([out["amount_satoshis"] for out in report["cases"]["late_activate"]["outputs"]] == [99_000],
          "incorrect activation payee amount")
    check([out["amount_satoshis"] for out in report["cases"]["refund"]["outputs"]] == [55_000, 44_000],
          "incorrect refund amounts")
    # Cancel a still-controlled input to invalidate a fully signed, unpublished Fund.
    second_coinbase = rpc("getblock", second, 1)["tx"][0]
    second_parent = rpc("getrawtransaction", second_coinbase, 1)
    second_amount = int(second_parent["vout"][0]["value"] * SATOSHIS)
    report["cancel_input_parent"] = {"txid": second_coinbase, "raw": second_parent["hex"], "block": second}
    delayed_fund = Spend(second_coinbase, 0, second_amount, p2pkh(mint),
                        ((LOCKED, locks[0]), (second_amount - LOCKED - FEE, p2pkh(mint))))
    cancel_input = Spend(second_coinbase, 0, second_amount, p2pkh(mint),
                         ((second_amount - FEE, p2pkh(mint)),))
    published_cancel = cancel_input.entry(signature(mint, cancel_input.digest()) + sized(pubkey(mint)))
    retained_fund = delayed_fund.entry(signature(mint, delayed_fund.digest()) + sized(pubkey(mint)))
    submit("cancel_input", published_cancel)
    included("cancel_input", mine()[0])
    submit("fund_after_cancel_input", retained_fund, "Missing inputs")
    rejected_cancel = Spend(coinbase, 0, amount, p2pkh(mint), ((amount - FEE, p2pkh(mint)),))
    submit("cancel_input_after_fund",
           rejected_cancel.entry(signature(mint, rejected_cancel.digest()) + sized(pubkey(mint))),
           "Missing inputs")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    with isolated_node() as (rpc, node):
        evidence = run_race(rpc, node)
    evidence["runner_sha256"] = sha256(Path(__file__).read_bytes()).hexdigest()
    with args.evidence.open("x") as output:
        json.dump(evidence, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
