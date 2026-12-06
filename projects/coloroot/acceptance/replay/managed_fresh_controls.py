"""Replay CR05 with independently funded verifier inputs."""

import argparse
from hashlib import file_digest, new, sha256
import json
import os
from pathlib import Path

from fourthgraph.benchmark.validation import Node, chain_verdict
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.native_payments import p2pkh_lock
from fourthgraph.bsv.pushtx import PUBLIC
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.spend import UTXO, build_spend, signing_preimage, signing_request
from fourthgraph.bsv.transaction import Input, Output, Transaction, blob
from fourthgraph.compiler.api import BuildRequest, build
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.compiler.source import evaluate
from fourthgraph.replay.workflow import TestKeys


FORTH = Path(__file__).resolve().parents[2] / "forth"
SIGHASH = 0x41
TRANSFER, FREEZE, UNFREEZE = b"\x00", b"\x01", b"\x02"


class Fixture:
    def __init__(self, node, proof_build=None):
        metadata = chain_metadata()
        if metadata["commit"] != CONTEXT_PIN:
            raise ValueError(f"expected pinned chain-gang {CONTEXT_PIN}")
        source = FORTH / "settlement-managed-fresh.fth"
        body = build(BuildRequest(source, entry="settle", options={"optimize": "safe"}))["artifact"]
        self.constructor = ScriptBuilder.from_file(FORTH / "managed-fresh-constructor.fth")
        self.code = self.constructor.emit("cr05-settlement-code", bytes.fromhex(body["script_hex"]))
        self.keys = TestKeys()
        self.proof_build = proof_build
        self.sponsor_role = "settle" if proof_build is None else "review"
        self.verifier_role = "review" if proof_build is None else "settle"
        fee_key = self.keys.public[self.sponsor_role]
        self.sponsor_lock = p2pkh_lock(new("ripemd160", sha256(fee_key).digest()).digest())
        if proof_build is None:
            self.verifier_code = push(self.keys.public[self.verifier_role]) + asm("OP_CHECKSIGVERIFY OP_1")
            self.verifier_lock = asm("OP_2DROP OP_CODESEPARATOR") + self.verifier_code
            policy_digest = sha256(b"CR05 managed settlement test profile").digest()
        else:
            self.verifier_code = proof_build.script_code
            self.verifier_lock = proof_build.verifier_lock
            policy_digest = proof_build.policy_digest
        self.identity, = evaluate(
            self.constructor.words["cr05-identity"], sha256(b"CR05 synthetic issuer").digest() + bytes(4),
            policy_digest, sha256(blob(self.verifier_lock)).digest(),
            self.keys.public["operator"],
        )
        self.cases = {}
        self.preparations = {}
        self.node = node
        self.chain_gang = metadata

    @staticmethod
    def funding(label, output):
        point = sha256(b"CR05 synthetic funding\0" + label.encode()).digest()
        return UTXO(Transaction((Input(point, 0),), (output,)), 0)

    def coin(self, sats, holder, *, frozen=False):
        owner = self.keys.public[holder]
        status = bytes((int(frozen),))
        lock = self.constructor.emit("cr05-token-lock", self.identity, owner, status, self.code)
        output = Output(sats, lock)
        wire, = evaluate(self.constructor.words["cr05-token-output"], sats, self.identity, owner, status, self.code)
        if wire != output.serialize():
            raise ValueError("Forth did not serialize the exact TxOut")
        return output

    def signature(self, tx, vin, previous, role, code):
        request = signing_request("cr05-fixture", tx, vin, previous, role, self.keys.public[role], SIGHASH, code)
        return self.keys.sign(request)

    def fee_witness(self, tx, vin, previous):
        signature = self.signature(tx, vin, previous, self.sponsor_role, self.sponsor_lock)
        return push(signature + bytes([SIGHASH])) + push(self.keys.public[self.sponsor_role])

    def companion(self, label, *, verifier_lock=None, sats=0, index=0):
        source = self.funding(f"verifier-{label}", Output(5_000, self.sponsor_lock))
        verifier = Output(sats, verifier_lock or self.verifier_lock)
        outputs = (verifier,) if index == 0 else (Output(1_000, self.sponsor_lock), verifier)
        draft = build_spend((source,), outputs)
        signed = draft.with_script(0, self.fee_witness(draft, 0, source))
        results = self.check(signed, (source,), (True,))
        prevout = UTXO(signed, index)
        self.preparations[label] = {"outpoint": prevout.outpoint.text(), "wire_bytes": len(signed.serialize()),
                                    **results}
        return prevout

    def check(self, tx, previous, expected):
        parents = tuple(utxo.parent for utxo in previous)
        accepted = chain_verdict(tx, parents)
        if accepted != all(expected):
            raise ValueError(f"{tx.txid()}: unexpected chain-gang verdict {accepted}")
        result = {"chain_gang": accepted}
        if self.node is not None:
            observed = tuple(self.node.verdicts(tx, parents, timeout_us=1_000_000))
            if observed != expected:
                raise ValueError(f"{tx.txid()}: unexpected Node verifier verdicts {observed}")
            result["node_verifyscript"] = observed
        return result

    def spend(self, label, tokens, holders, outputs, companion, *, action=TRANSFER,
              proof_opening=None, redirected_change=False, reject=False):
        sponsor = self.funding(f"sponsor-{label}", Output(50_000, self.sponsor_lock))
        previous = (*tokens, sponsor, companion)
        change = p2pkh_lock(bytes(20)) if redirected_change else self.sponsor_lock
        draft = build_spend(previous, (*outputs, Output(49_000, change)))
        points = b"".join(txin.outpoint() for txin in draft.inputs)
        ordered = b"".join(output.serialize() for output in draft.outputs)
        final = draft
        opened = companion.parent if proof_opening is None else proof_opening
        opened_raw = opened.serialize()
        for vin, (token, holder) in enumerate(zip(tokens, holders, strict=True)):
            partner = tokens[1 - vin].parent.serialize() if len(tokens) == 2 else b""
            preimage = signing_preimage(draft, vin, token, self.code, SIGHASH)
            signature = self.signature(draft, vin, token, holder, self.code)
            witness = self.constructor.emit("cr05-holder-unlock", points, partner, sponsor.parent.serialize(),
                                            opened_raw, ordered, action, preimage, signature)
            final = final.with_script(vin, witness)
        sponsor_vin = len(tokens)
        final = final.with_script(sponsor_vin, self.fee_witness(draft, sponsor_vin, sponsor))
        verifier_vin = sponsor_vin + 1
        view = signing_preimage(draft, verifier_vin, companion, self.verifier_code, SIGHASH)
        signature = self.signature(draft, verifier_vin, companion, self.verifier_role, self.verifier_code)
        proof = None
        if self.proof_build is None:
            packet = push(b"CR05 signature-only fixture")
        else:
            proof = self.proof_build.prove(draft, companion, label=label)
            if proof.preimage != view:
                raise ValueError("proof view differs from the actual verifier signing request")
            packet = proof.packet
        witness = push(signature + bytes([SIGHASH])) + push(view) + packet
        final = final.with_script(verifier_vin, witness)
        results = self.check(final, previous, (not reject,) * len(tokens) + (True, True))
        row = {"txid": final.txid(), "verifier": companion.outpoint.text(), "wire_bytes": len(final.serialize()),
               "direct_verifier_parent_bytes": len(opened_raw),
               "direct_verifier_parent_push_bytes": len(tokens) * len(push(opened_raw)), **results}
        if proof is not None:
            row.update(proof_sha256=proof.proof_sha256, proof_packet_bytes=len(packet),
                       snarkjs_verified=True, proof_public_signals=proof.public_signals)
            actual = {"transaction_hex": final.serialize().hex(),
                      "previous_transactions": [utxo.parent.serialize().hex() for utxo in previous], **row}
            (self.proof_build.output / "settlement.json").write_text(json.dumps(actual, indent=2) + "\n")
        self.cases[label] = row
        return final


def load_proof_build(setup, tools_path, output):
    from prover import Build, LINKER_REVISION, ProofTools, SPV_REVISION, _check_checkout

    tools = ProofTools(**{key: Path(value) for key, value in json.loads(tools_path.read_bytes()).items()})
    _check_checkout(tools.spv_checkout, SPV_REVISION)
    _check_checkout(tools.linker_checkout, LINKER_REVISION)
    setup, output = setup.resolve(), output.resolve()
    receipt = json.loads((setup / "build.json").read_bytes())
    if receipt["parameters"]["approval"] != "test-only" or receipt["companion_sats"] != 0:
        raise ValueError("expected a retained zero-value test-only verifier")
    circuit = "colorroot_spend_view"
    names = {f"{circuit}.TEST-ONLY.zkey": receipt["parameters"]["zkey_sha256"],
             f"{circuit}.TEST-ONLY.vk.json": receipt["parameters"]["vk_sha256"],
             "verifier.script": receipt["verifier_sha256"]}
    for name, digest in names.items():
        with (setup / name).open("rb") as artifact:
            if file_digest(artifact, "sha256").hexdigest() != digest:
                raise ValueError(f"retained verifier artifact differs from its build receipt: {name}")
    lock = (setup / "verifier.script").read_bytes()
    signer = TestKeys().public["settle"]
    code = push(signer) + asm("OP_CHECKSIGVERIFY") + push(PUBLIC) + asm("OP_CHECKSIG")
    if not lock.endswith(asm("OP_CODESEPARATOR") + code):
        raise ValueError("retained verifier must use the fixture companion key")
    output.mkdir(parents=True)
    for name in (*names, f"{circuit}_js", "verifier-component"):
        (output / name).symlink_to(setup / name)
    return Build(output, tools, bytes.fromhex(receipt["policy_digest"]), 0, lock, code, sha256(blob(lock)).digest())


def replay_actual(setup, tools_path, output, node=None):
    proof_build = load_proof_build(setup, tools_path, output)
    fixture = Fixture(node, proof_build)
    prepared = tuple(fixture.companion(f"actual-{number}") for number in range(1, 8))
    if len({coin.outpoint for coin in prepared}) != 7:
        raise ValueError("expected seven independently funded verifier outpoints")
    source = fixture.funding("synthetic-real-proof-token", fixture.coin(10_000, "alice"))
    label = "actual-seventh-verifier"
    fixture.spend(label, (source,), ("alice",), (fixture.coin(10_000, "bob"),), prepared[-1])
    return {"scope": "One Groth16 settlement from a synthetic CR05 output, using the seventh signed verifier preparation",
            "retained_setup": str(setup.resolve()), "proof_output": str(proof_build.output),
            "script_code_bytes": len(fixture.code), "script_code_sha256": sha256(fixture.code).hexdigest(),
            "verifier_lock_bytes": len(proof_build.verifier_lock), "chain_gang": fixture.chain_gang,
            "bsv_node_version": node.version if node else None,
            "preparations": fixture.preparations, "settlement": fixture.cases[label]}


def replay(node=None):
    fixture = Fixture(node)
    initial = fixture.funding("issued", fixture.coin(6_000, "alice"))
    frozen = fixture.spend("freeze", (initial,), ("operator",), (fixture.coin(6_000, "alice", frozen=True),),
                     fixture.companion("freeze"), action=FREEZE)
    active = fixture.spend("unfreeze", (UTXO(frozen, 0),), ("operator",), (fixture.coin(6_000, "alice"),),
                     fixture.companion("unfreeze"), action=UNFREEZE)
    paid = fixture.spend("full-payment", (UTXO(active, 0),), ("alice",), (fixture.coin(6_000, "bob"),),
                   fixture.companion("with-other-output", index=1))
    split = fixture.spend("split", (UTXO(paid, 0),), ("bob",), (fixture.coin(4_000, "alice"), fixture.coin(2_000, "bob")),
                    fixture.companion("split"))
    left = fixture.spend("left-parent", (UTXO(split, 0),), ("alice",), (fixture.coin(4_000, "alice"),), fixture.companion("left"))
    right = fixture.spend("right-parent", (UTXO(split, 1),), ("bob",), (fixture.coin(2_000, "bob"),), fixture.companion("right"))
    merged = fixture.spend("distinct-parent-merge", (UTXO(left, 0), UTXO(right, 0)), ("alice", "bob"),
                     (fixture.coin(6_000, "alice"),), fixture.companion("merge"))
    fixture.spend("onward-payment", (UTXO(merged, 0),), ("alice",), (fixture.coin(6_000, "bob"),), fixture.companion("onward"))
    positive_outpoints = {case["verifier"] for case in fixture.cases.values()}
    if len(positive_outpoints) != len(fixture.cases) or len(positive_outpoints) <= 6:
        raise ValueError("the lifecycle must use more than six distinct verifier outpoints")

    payment = (initial,), ("alice",), (fixture.coin(6_000, "bob"),)
    foreign = asm("OP_2DROP OP_NOP OP_CODESEPARATOR") + fixture.verifier_code
    fixture.spend("foreign-verifier-lock", *payment, fixture.companion("foreign", verifier_lock=foreign), reject=True)
    fixture.spend("nonzero-verifier", *payment, fixture.companion("nonzero", sats=1), reject=True)
    actual = fixture.companion("parent-control")
    forged = fixture.companion("other-parent")
    fixture.spend("wrong-verifier-parent", *payment, actual, proof_opening=forged.parent, reject=True)
    fixture.spend("redirected-sponsor-change", *payment, actual, redirected_change=True, reject=True)
    fixture.spend("frozen-holder-spend", (UTXO(frozen, 0),), ("alice",), (fixture.coin(6_000, "bob"),), actual, reject=True)

    return {"scope": "CR05 signed Script replay with synthetic initial funds and a signature-only verifier fixture",
            "script_code_bytes": len(fixture.code), "script_code_sha256": sha256(fixture.code).hexdigest(),
            "chain_gang": fixture.chain_gang, "bsv_node_version": node.version if node else None,
            "accepted_fresh_verifier_outpoints": len(positive_outpoints), "preparations": fixture.preparations,
            "cases": fixture.cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", action="store_true", help="also validate every input on the isolated BSV Node")
    parser.add_argument("--proof-setup", type=Path, help="retained Groth16 test setup for one real settlement")
    parser.add_argument("--proof-tools", type=Path, help="pinned proof tools JSON")
    parser.add_argument("--proof-output", type=Path, help="new directory for the actual proof and signed transaction")
    args = parser.parse_args()
    proof_args = (args.proof_setup, args.proof_tools, args.proof_output)
    if any(proof_args) and not all(proof_args):
        parser.error("the actual proof run requires --proof-setup, --proof-tools and --proof-output")
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"]) if args.node else None
    if node is not None and node.call("getconnectioncount", []) != 0:
        parser.error("Script replay requires a peerless regtest node")
    report = replay_actual(*proof_args, node=node) if all(proof_args) else replay(node)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
