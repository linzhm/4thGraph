"""Verify 4thGraph Path transitions with explicit prevouts on an isolated BSV node.

This is not a broadcast, mined chain, UTXO-currentness or parent-authority proof.
All signing keys and parent transactions are synthetic test fixtures.
"""
from dataclasses import replace
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from namespace_project.path import ALPHABET, PathState, script, tx
from namespace_project._fixture import _key, funding_witness
from namespace_project.auction import payments
from test_character_path import sample
from verify_node import FLAGS, IMAGE, NODE_ARGS, node


def sponsor(nonce):
    key, public, _ = _key(7)
    parent = tx.Transaction((tx.Input(bytes([nonce]) * 32, 0),), (tx.Output(30000, payments.p2pk_lock(public)),))
    def sign(_parent, _candidate, _index, digest):
        return funding_witness(key, digest, 0x41, script.push)
    return parent, sign


def make(path, parent, vout, nonce, char):
    funding, signer = sponsor(nonce)
    candidate = path.candidate(parent, vout, funding, 0, char)
    return path.sign(candidate, parent, funding, char, signer, min_fee=1, max_fee=30000), funding, signer


def mutated(path, candidate, parent, funding, signer, *, ordinal, free):
    # Rebind both signatures to mutated transaction, so stale signing material is not the reason for rejection.
    blank = replace(candidate, inputs=tuple(replace(x, script=b"") for x in candidate.inputs))
    image = tx.preimage_forkid(blank, 0, parent.outputs[blank.inputs[0].vout].value, path.code, 0x41)
    witness = (script.push(blank.inputs[1].outpoint()) + script.number(ordinal)
               + script.push(free) + script.push(image))
    funding_out = funding.outputs[blank.inputs[1].vout]
    digest = tx.hash256(tx.preimage_forkid(blank, 1, funding_out.value, funding_out.script, 0x41))
    return blank.with_script(0, witness).with_script(1, signer(funding, blank, 1, digest))


def hypothetical(path, parent, vout, funding, signer, char):
    """Forge the complete would-be transition, including invalid next states.

    This deliberately bypasses the Python constructor's guard to exercise the
    Forth lock itself. The parent is synthetic and need not have valid ancestry.
    """
    state = path.state(parent.outputs[vout])
    ordinal = ALPHABET.index(ord(char))
    mask = state.mask[:ordinal] + b"\x01" + state.mask[ordinal + 1:]

    def raw_path(mask, prefix):
        return tx.Output(path.path_amount, script.push(mask + prefix) + b"\xab" + path.code)

    successor = raw_path(mask, state.prefix)
    child = raw_path(bytes(len(ALPHABET)), state.prefix + char.encode("ascii"))
    outputs = (successor, child) if char == "-" else (path.free_output, successor, child)
    candidate = tx.Transaction((tx.Input(parent.txid_wire(), vout), tx.Input(funding.txid_wire(), 0)), outputs)
    free = b"" if char == "-" else path.free_output.serialize()
    return mutated(path, candidate, parent, funding, signer, ordinal=ordinal, free=free)


def main():
    root, path = sample()
    start = tx.Transaction((tx.Input(bytes([1]) * 32, 0),), (path.path(PathState()),))
    m, fund_m, sign_m = make(path, start, 0, 10, "m")
    mo, fund_o, _ = make(path, m, 2, 11, "o")
    b, fund_b, sign_b = make(path, m, 1, 12, "b")
    hyphen, fund_h, _ = make(path, m, 2, 13, "-")
    changed = replace(m, outputs=(tx.Output(m.outputs[0].value - 1, m.outputs[0].script),) + m.outputs[1:])
    changed = mutated(path, changed, start, fund_m, sign_m, ordinal=ALPHABET.index(ord("m")), free=changed.outputs[0].serialize())
    duplicate = hypothetical(path, m, 1, fund_b, sign_b, "m")
    leading_hyphen = hypothetical(path, start, 0, fund_m, sign_m, "-")
    parent_62 = tx.Transaction((tx.Input(bytes([50]) * 32, 0),), (path.path(PathState(b"a" * 62)),))
    last_char, fund_long, sign_long = make(path, parent_62, 0, 51, "b")
    ending_hyphen = hypothetical(path, parent_62, 0, fund_long, sign_long, "-")
    parent_63 = tx.Transaction((tx.Input(bytes([52]) * 32, 0),), (path.path(PathState(b"a" * 63)),))
    overlong = hypothetical(path, parent_63, 0, fund_long, sign_long, "b")
    unsigned = m.with_script(1, b"")
    # An actual Path-created Free can construct an OPEN with this same compiled
    # Free policy. A same-script fake can also pass Script: authenticated Path
    # ancestry remains necessary and is tested separately by the YNS verifier.
    _, _, leader = _key(5)
    def opening(free, nonce):
        funding, signer = sponsor(nonce)
        state = root.first_state(free, leader, bytes(32), 10000)
        candidate = root.opening(free, funding, state)
        return root.opening_witness(candidate, free, funding, signer, state), funding
    opened, fund_open = opening(m, 14)
    fake_free = tx.Transaction((tx.Input(bytes([42]) * 32, 0),), (path.free_output,))
    fake_opened, fund_fake = opening(fake_free, 15)
    variants = (("allocate_m", m, start, fund_m, ("ok", "ok")),
                ("descendant_mo", mo, m, fund_o, ("ok", "ok")),
                ("sibling_b", b, m, fund_b, ("ok", "ok")),
                ("intermediate_hyphen", hyphen, m, fund_h, ("ok", "ok")),
                ("changed_free_rebound", changed, start, fund_m, ("error", "ok")),
                ("duplicate_branch_rebound", duplicate, m, fund_b, ("error", "ok")),
                ("leading_hyphen", leading_hyphen, start, fund_m, ("error", "ok")),
                ("length_62_to_63", last_char, parent_62, fund_long, ("ok", "ok")),
                ("terminal_hyphen", ending_hyphen, parent_62, fund_long, ("error", "ok")),
                ("length_63_to_64", overlong, parent_63, fund_long, ("error", "ok")),
                ("missing_sponsor_signature", unsigned, start, fund_m, ("ok", "error")),
                ("open_real_path_free", opened, m, fund_open, ("ok", "ok")),
                ("open_fake_same_script_needs_source_proof", fake_opened, fake_free, fund_fake, ("ok", "ok")))
    results = []
    with TemporaryDirectory(prefix="yns-character-path-node-") as folder:
        with node(Path(folder).resolve()) as (rpc, version):
            for name, candidate, previous, funding, expected in variants:
                payload = []
                for i, (item, parent) in enumerate(zip(candidate.inputs, (previous, funding), strict=True)):
                    if item.txid != parent.txid_wire() or item.vout >= len(parent.outputs):
                        raise ValueError("supplied previous transaction does not match actual input")
                    output = parent.outputs[item.vout]
                    payload.append({"tx": candidate.serialize().hex(), "n": i, "flags": FLAGS, "reportflags": True,
                                    "txo": {"lock": output.script.hex(), "value": output.value, "height": 2}})
                request = json.dumps(payload, separators=(",", ":")) + "\nfalse\n5000\n"
                raw = subprocess.run(["container", "exec", "--interactive", rpc.container_id, "bitcoin-cli",
                                      "-regtest", "-datadir=/data", "-stdin", "verifyscript"],
                                     input=request, text=True, capture_output=True, check=True, timeout=90).stdout
                outcome = json.loads(raw)
                got = tuple(row.get("result") for row in outcome)
                if got != expected or any(row.get("flags") != FLAGS for row in outcome):
                    raise ValueError(f"{name}: expected {expected}, got {outcome}")
                reason = {"duplicate_branch_rebound": "OP_EQUALVERIFY", "leading_hyphen": "OP_VERIFY",
                          "terminal_hyphen": "OP_VERIFY", "length_63_to_64": "OP_VERIFY"}.get(name)
                if reason and reason not in outcome[0].get("description", ""):
                    raise ValueError(f"{name}: unexpected Path rejection reason: {outcome}")
                results.append({"case": name, "bytes": len(candidate.serialize()), "inputs": outcome})
    print(json.dumps({"status": "pass", "node": version, "image": IMAGE, "node_arguments": NODE_ARGS,
                      "scope": "synthetic explicit-prevout Script checks; no broadcast, mining or currentness",
                      "free_script_bytes": len(root.free_lock), "path_code_bytes": len(path.code), "cases": results}, indent=2))


if __name__ == "__main__": main()
