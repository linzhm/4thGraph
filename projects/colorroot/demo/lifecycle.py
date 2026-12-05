"""Build and execute a fresh ColorRoot settlement lifecycle using test-only keys."""

import argparse
from dataclasses import asdict, replace
from hashlib import sha256
import json
import os
from pathlib import Path

from fourthgraph.benchmark.validation import Node, chain_metadata, chain_verdict
from fourthgraph.bsv.engine import CONTEXT_PIN
from fourthgraph.bsv.script import push, script_operations
from fourthgraph.bsv.spend import UTXO, build_spend, signing_request
from fourthgraph.bsv.transaction import Input, Output, Transaction, hash256
from fourthgraph.replay.workflow import TestKeys

from contract import SettlementPolicy, decode_token_script, script_code, token_output, token_signing_request, token_unlock
from issuance_intent import build_issuance
from payment_intent import SIGHASH, TokenState, TransferPolicy, _owner_lock, build_transfer
from prover import ProofTools, setup
from settlement_receipt import SettlementVerifier, make_receipt


SUPPLY = 10_000
SETTLEMENT_FEE = 1_250_000
SPONSOR_FUNDING = 2_000_000
PREPARATION_FUNDING = 500_000
PROOF_FUNDING_SATS = 0
POLICY_DOMAIN = b"ColorRoot/test-dye-v1\x00"


def _policy_digest(anchor):
    ident = anchor.outpoint
    return sha256(POLICY_DOMAIN + ident.txid + ident.vout.to_bytes(4, "little")
                  + SUPPLY.to_bytes(8, "little")).digest()


def _json(path, payload):
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


class Demo:
    def __init__(self, directory, tools, *, mine=False):
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.tools = tools
        self.keys = TestKeys()
        self.engine = chain_metadata()
        if self.engine["commit"] != CONTEXT_PIN:
            raise ValueError(f"expected pinned chain-gang {CONTEXT_PIN}")
        cookie = os.environ.get("REGTEST_COOKIE")
        self.node = Node(os.environ["REGTEST_URL"], cookie) if cookie else None
        self.regtest = None
        if mine:
            from regtest import RegtestDemo

            if self.node is None:
                raise ValueError("mining requires the isolated regtest launcher")
            self.regtest = RegtestDemo(self.node)
        self.transactions = {}
        self.cases = {}
        self.receipt_checks = {}

    def _record(self, tx):
        self.transactions[tx.txid()] = tx.serialize().hex()

    def _ordinary_funding(self, label, owner, sats):
        output = Output(sats, _owner_lock(self.keys.public[owner]))
        if self.regtest is None:
            entropy = sha256(b"ColorRoot/synthetic-funding/v1\x00" + label.encode()).digest()
            tx = Transaction((Input(entropy, 0),), (output,))
        else:
            tx, evidence = self.regtest.fund((output,))
            self.cases["fund-" + label] = {"txid": tx.txid(), "inclusion": evidence["inclusion"]}
        self._record(tx)
        return UTXO(tx, 0)

    def _sign(self, role, request):
        if request.public_key != self.keys.public[role]:
            raise ValueError(f"{role}: fixture signing request uses a different key")
        return self.keys.sign(replace(request, authorizer=role))

    def _sign_p2pkh(self, tx, role, request):
        witness = push(self._sign(role, request) + bytes([request.sighash]))
        return tx.with_script(request.input_index, witness + push(request.public_key))

    def _check(self, name, tx, parents, *, expected_inputs=None, **extra):
        expected = all(expected_inputs) if expected_inputs is not None else True
        chain = chain_verdict(tx, parents)
        if chain != expected:
            raise ValueError(f"{name}: chain-gang returned {chain}, expected {expected}")
        report = {
            "txid": tx.txid(), "bytes": len(tx.serialize()),
            "inputs": [f"{item.txid[::-1].hex()}:{item.vout}" for item in tx.inputs],
            "outputs_sats": [output.value for output in tx.outputs],
            "chain_gang": "accepted" if chain else "rejected", **extra,
        }
        if self.node:
            actual = self.node.verdicts(tx, parents, timeout_us=1_000_000)
            if actual != (expected_inputs if expected_inputs is not None else [True] * len(tx.inputs)):
                raise ValueError(f"{name}: independent Node returned {actual}")
            report["node_verifyscript"] = actual
        self._record(tx)
        admission = None
        if self.regtest and expected:
            admission = self.regtest.mine(tx, require_block=False)
            report["inclusion"] = admission["inclusion"]
            report["admission"] = {key: value for key, value in admission.items()
                                   if key not in {"raw", "inclusion"}}
        self.cases[name] = report
        _json(self.directory / "progress.json", self.cases)
        if admission and not admission["mined"]:
            from regtest import RegtestAdmissionError

            _json(self.directory / "transactions.json", self.transactions)
            raise RegtestAdmissionError(admission)

    def _companion(self, label):
        funding = self._ordinary_funding("proof-" + label, "settle", PREPARATION_FUNDING)
        output = Output(PROOF_FUNDING_SATS, self.build.verifier_lock)
        draft = build_spend((funding,), (output,))
        request = signing_request("colorroot-prepare-proof", draft, 0, funding, "settle",
                                  self.keys.public["settle"], SIGHASH, funding.output.script)
        signed = self._sign_p2pkh(draft, "settle", request)
        self._check("prepare-" + label, signed, (funding.parent,), fee_sats=funding.output.value - output.value)
        return UTXO(signed, 0)

    def _transfer_policy(self, companion=None):
        def open_lock(script):
            owner = decode_token_script(self.contract, script)
            if owner is None:
                return None
            return TokenState(self.contract.anchor, self.policy_id.hex(), owner)

        return TransferPolicy(self.contract.anchor, self.policy_id.hex(), open_lock,
                              approved_auxiliary_inputs=(companion.outpoint,) if companion else ())

    def _token_output(self, role, sats):
        return token_output(self.contract, self.keys.public[role], sats)

    def _mint(self, anchor):
        sponsor = self._ordinary_funding("issuance", "operator", SPONSOR_FUNDING)
        intent = build_issuance(anchor, sponsor, self._token_output("alice", SUPPLY),
                                policy=self._transfer_policy(), issuer_key=self.keys.public["operator"],
                                fee_sats=SETTLEMENT_FEE)
        signed = self._sign_p2pkh(intent.tx, "operator", intent.issuer_signing_request())
        signed = self._sign_p2pkh(signed, "operator", intent.sponsor_signing_request(self.keys.public["operator"]))
        self._check("issuance", signed, (anchor.parent, sponsor.parent), fee_sats=intent.budget.fee_sats,
                    issuance_anchor=anchor.outpoint.text(), issued_sats=SUPPLY)
        return signed

    def _transfer(self, label, tokens, holders, destinations):
        sponsor = self._ordinary_funding(label, "operator", SPONSOR_FUNDING)
        companion = self._companion(label)
        previous = (*tokens, sponsor, companion)
        parents = tuple(utxo.parent for utxo in previous)
        outputs = tuple(self._token_output(owner, sats) for owner, sats in destinations)
        intent = build_transfer(previous, outputs, policy=self._transfer_policy(companion), fee_sats=SETTLEMENT_FEE)
        draft = intent.tx
        proof = self.build.prove(draft, companion, label=label)
        signed = draft
        for vin, holder in enumerate(holders):
            request = token_signing_request(draft, vin, previous, self.contract)
            signed = signed.with_script(vin, token_unlock(request, self._sign(holder, request)))
        signed = self._sign_p2pkh(signed, "operator",
                                  intent.sponsor_signing_request(self.keys.public["operator"]))
        proof_request = signing_request("colorroot-proof", draft, len(previous) - 1, companion, "settle",
                                        self.keys.public["settle"], SIGHASH, self.build.script_code)
        if proof_request.digest != hash256(proof.preimage):
            raise ValueError("proof material uses a different companion signing view")
        proof_sig = self._sign("settle", proof_request) + bytes([SIGHASH])
        signed = signed.with_script(proof_request.input_index, push(proof_sig) + push(proof.preimage) + proof.packet)
        self._check(label, signed, parents, fee_sats=intent.budget.fee_sats,
                    colored_sats=[output.value for output in outputs],
                    proof_public_signals=proof.public_signals, proof_sha256=proof.proof_sha256)
        self._check_received(label, signed, companion, destinations)
        return signed, parents

    def _check_received(self, label, transaction, companion, destinations):
        # Each recipient verifies an exact output with an empty local store and
        # the same locally provisioned test VK. The only parent supplied here
        # is the executing proof companion for the current payment.
        proof_path = self.build.output / "proofs" / label / "proof.json"
        proof_document = json.loads(proof_path.read_bytes())
        path = self.directory / "receipts"
        path.mkdir(exist_ok=True)
        for vout, (owner, sats) in enumerate(destinations):
            coin = UTXO(transaction, vout)
            receipt = make_receipt(transaction, vout, companion, proof_document)
            name = f"{label}-{vout}"
            _json(path / f"{name}.json", receipt)
            self.receipt_checks[name] = self.receiver.verify(
                receipt, expected_outpoint=coin.outpoint, expected_sats=sats, expected_owner=self.keys.public[owner],
            )

    def run(self, *, quick=False):
        anchor = self._ordinary_funding("issuer-anchor", "operator", SUPPLY)
        self.policy_id = _policy_digest(anchor)
        self.build = setup(output=self.directory / "proof", tools=self.tools,
                           public_key=self.keys.public["settle"], policy_digest=self.policy_id,
                           companion_sats=PROOF_FUNDING_SATS)
        self.contract = SettlementPolicy(anchor.outpoint, self.policy_id, self.build.verifier_field_hash)
        vk = self.build.output / "colorroot_spend_view.TEST-ONLY.vk.json"
        vk_digest = sha256(vk.read_bytes()).hexdigest()
        self.receiver = SettlementVerifier(self.contract, self.build.script_code, vk, vk_digest, self.tools.snarkjs)
        _json(self.directory / "settlement-profile.json", {
            "issuance_anchor": anchor.outpoint.text(), "policy_sha256": self.policy_id.hex(),
            "token_script_code_sha256": sha256(script_code()).hexdigest(),
            "companion_script_field_sha256": self.build.verifier_field_hash.hex(),
            "companion_script_code": self.build.script_code.hex(), "verification_key_sha256": vk_digest,
            "scope": "locally approved test-only settlement verifier configuration",
        })
        mint = self._mint(anchor)
        full, _ = self._transfer("payment", (UTXO(mint, 0),), ("alice",), (("bob", SUPPLY),))
        respend, parents = self._transfer("respend", (UTXO(full, 0),), ("bob",), (("alice", SUPPLY),))
        self._check("missing-proof", respend.with_script(len(respend.inputs) - 1, b""), parents,
                    expected_inputs=[True, True, False])
        signature, preimage, _ = script_operations(respend.inputs[-1].script)
        _, _, old_packet = script_operations(full.inputs[-1].script)
        wrong = respend.with_script(len(respend.inputs) - 1, signature + preimage + old_packet)
        self._check("other-payment-proof", wrong, parents, expected_inputs=[True, True, False])
        last = respend
        if not quick:
            split, _ = self._transfer("split", (UTXO(respend, 0),), ("alice",), (("bob", 4_000), ("review", 6_000)))
            left, _ = self._transfer("left", (UTXO(split, 0),), ("bob",), (("alice", 4_000),))
            right, _ = self._transfer("right", (UTXO(split, 1),), ("review",), (("bob", 6_000),))
            last, _ = self._transfer("merge", (UTXO(left, 0), UTXO(right, 0)), ("alice", "bob"),
                                     (("review", SUPPLY),))
        received = UTXO(last, 0)
        _json(self.directory / "transactions.json", self.transactions)
        _json(self.directory / "report.json", {
            "scope": "ColorRoot proof-required settlement using deterministic test-only keys",
            "network": "bsv-regtest",
            "policy_sha256": self.policy_id.hex(),
            "chain_gang": self.engine,
            "bsv_node_version": self.node.version if self.node else None,
            "regtest_policy": os.environ.get("SCRIPT_LAB_REGTEST_PROFILE") if self.regtest else None,
            "funding": "mined-regtest" if self.regtest else "synthetic",
            "cases": self.cases,
            "settlement_receipts": self.receipt_checks,
            "terminal": {"outpoint": received.outpoint.text(), "colored_sats": received.output.value},
            "detached_recursive_provenance": "not_run",
            "terminal_spend_observation": self.regtest.observe(received.outpoint) if self.regtest else "unknown",
        })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("output", "spv-checkout", "linker-checkout", "circom", "snarkjs", "ptau"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--mine", action="store_true", help="submit and mine on fresh peerless regtest")
    parser.add_argument("--quick", action="store_true", help="run issuance and two consecutive 1→1 transfers")
    args = parser.parse_args()
    tools = ProofTools(spv_checkout=args.spv_checkout.resolve(), linker_checkout=args.linker_checkout.resolve(),
                       circom=args.circom.resolve(), snarkjs=args.snarkjs.resolve(), ptau=args.ptau.resolve())
    Demo(args.output.resolve(), tools, mine=args.mine).run(quick=args.quick)
    print(args.output / "report.json")


if __name__ == "__main__":
    main()
