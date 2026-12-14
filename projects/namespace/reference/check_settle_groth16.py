"""Replay the official RISC Zero pairing and journal binding on both SETTLE roles."""

from argparse import ArgumentParser
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

from tx_engine import Context, Script

from check_history_input import ROOT, ScriptBuilder, replay, require, script, tx
from check_history_v8 import IMAGE
from fourthgraph.verification.groth16_bn254 import ScriptVerifier, build_adapter
from native_history_acceptance import lineage

FIXTURE = ROOT / "reference/fixtures/two-bid-groth16"
VK_DIGEST = "18301ef2b357cbc41fbfb3ca5ba6bf0dc0711255eab37666f6b3672d44bf553a"
CONTROL_ROOT = bytes.fromhex("e6feef13db7aed4a731c7b0852de1f5c89b137726073f625d05333184d3a551d")
CONTROL_ID = bytes.fromhex("de81d091ba14062acb5023b3b36deee95624e3fd47475cb7ff64aed5f9eac20a")


def proof_from_seal(seal):
    require(len(seal) == 256, "wrong Groth16 seal size")
    limbs = [str(int.from_bytes(seal[i:i + 32], "big")) for i in range(0, len(seal), 32)]
    # RISC Zero seal uses imaginary, real order for each Fp2 coordinate.
    return {"A": limbs[:2], "B": [limbs[i] for i in (3, 2, 5, 4)], "C": limbs[6:]}


def tagged(tag, *items):
    return sha256(sha256(tag.encode()).digest() + b"".join(items) + len(items).to_bytes(2, "little")).digest()


def claim_inputs(journal):
    output = tagged("risc0.Output", sha256(journal).digest(), bytes(32))
    state = sha256(sha256(b"risc0.SystemState").digest() + bytes(36) + b"\x01\x00").digest()
    claim = sha256(sha256(b"risc0.ReceiptClaim").digest() + bytes(32) + IMAGE + state
                   + output + bytes(8) + b"\x04\x00").digest()
    return [str(int.from_bytes(half, "little")) for half in (claim[:16], claim[16:])]


def key_digest(key):
    """Recompute the SDK's tagged key digest after converting the Fp2 coordinates."""
    def point_digest(point):
        coords = ([part for pair in point[:2] for part in reversed(pair)]
                  if isinstance(point[0], list) else point[:2])
        return sha256(b"".join(int(value).to_bytes(32, "big") for value in coords)).digest()

    ic = bytes(32)
    for point in reversed(key["IC"]):
        ic = tagged("risc0_groth16.VerifyingKey.IC", point_digest(point), ic)
    public = [point_digest(key[name]) for name in ("vk_alpha_1", "vk_beta_2", "vk_gamma_2", "vk_delta_2")]
    return tagged("risc0_groth16.VerifyingKey", *public, ic).hex()


def gate_parts(adapter, workspace, context, *, image_id=IMAGE):
    require(len(image_id) == 32, "invalid image id")
    key = (FIXTURE / "verification_key.json").read_bytes()
    require(key_digest(json.loads(key)) == VK_DIGEST, "wrong official key")
    static = {0: CONTROL_ROOT[:16], 1: CONTROL_ROOT[16:], 4: CONTROL_ID}
    pins = {slot: str(int.from_bytes(value, "little")) for slot, value in static.items()}
    backend = ScriptVerifier(adapter, key, workspace)
    pairing = backend.emit(None, runtime_claim_pins=pins)
    bindings = {"image-id": image_id, "approved-auction-context": context}
    prefix = ScriptBuilder.from_file(ROOT / "forth/settle-v8-groth16.fth", bindings=bindings).emit(
        "settle-v8-groth16-inputs", b"")
    finish = script.asm("OP_VERIFY OP_2DROP OP_2DROP OP_DROP OP_1")
    return prefix, pairing, finish, backend, pins


def compile_comparison(adapter, workspace):
    opening = (FIXTURE / "open.journal").read_bytes()
    context = sha256(opening[40:104] + opening[136:180] + opening[368:580]).digest()
    prefix, pairing, finish, backend, pins = gate_parts(adapter, workspace, context)
    statement = json.loads((FIXTURE / "statement.json").read_bytes())
    require(statement["verifying_key_digest"] == VK_DIGEST, "wrong key digest")
    require(bytes.fromhex(statement["image_id"]) == IMAGE, "wrong image")
    values = [str(int(value, 16)) for value in statement["public_inputs_be_hex"]]
    require(all(values[slot] == value for slot, value in pins.items()), "wrong official control values")
    require(values[2:4] == claim_inputs((FIXTURE / "frontier.journal").read_bytes()), "wrong SDK claim")
    proof = proof_from_seal((FIXTURE / "confirmation.seal").read_bytes())
    witness = backend.emit(values, proof, runtime_claim_pins=pins)
    alternate = values[:2] + claim_inputs(opening) + values[4:]
    wrong_witness = backend.emit(alternate, proof, runtime_claim_pins=pins)
    return prefix + pairing + finish, witness, wrong_witness, len(prefix)


def run(runar, workspace):
    workspace.mkdir(parents=True, exist_ok=True)
    adapter = workspace / "adapter"
    build_adapter(runar, adapter)
    lock, witness, wrong_witness, prefix_bytes = compile_comparison(adapter, workspace)
    graph = [tx.Transaction.parse(bytes.fromhex(raw)) for raw in lineage()["source_wire"]]
    root, tip, settle = graph[0], graph[-2], graph[-1]
    replay(settle, (tip, root))
    journal = (FIXTURE / "frontier.journal").read_bytes()
    opening = (FIXTURE / "open.journal").read_bytes()
    require(journal[212:244] == tip.txid_wire(), "wrong signed BID fixture")
    # A witness alone cannot add an opcode to either of the existing BID outputs.
    supplied = settle.with_script(0, witness + script.push(journal) + settle.inputs[0].script)
    replay(supplied, (tip, root), reject=True)
    changed_coin = replace(tip.outputs[0], script=tip.outputs[0].script + lock)
    changed_tip = replace(tip, outputs=(changed_coin, *tip.outputs[1:]))
    require(changed_tip.txid_wire() != tip.txid_wire(), "changed output code retained the old txid")
    result = {"pairing_binding_bytes": len(lock), "public_binding_bytes": prefix_bytes,
              "pairing_witness_bytes": len(witness), "settle_txid": settle.txid(),
              "original_settle_bytes": len(settle.serialize()),
              "proof_witness_on_original_lock": "rejected", "changed_lock_preserved_bid_txid": False, "roles": []}
    for role in (0, 1):
        coin = tip.outputs[role]
        state = coin.script[2:139]
        code = coin.script[140:]
        require(coin.script == script.push(state) + b"\xab" + code and state[0] == role, "wrong pair lock")
        require(sha256(code).digest() == journal[104:136], "wrong journal policy")
        preimage = tx.preimage_forkid(settle, role, coin.value, code, 0x41)
        require(preimage[68:104] == tx.Input(tip.txid_wire(), role).outpoint()
                and settle.inputs[role].script.endswith(script.push(preimage)), "wrong signed ALL input")

        def evaluate(candidate, proof=witness, spend_state=state):
            unlock = proof + script.push(candidate) + script.push(preimage) + script.push(spend_state)
            context = Context(script=Script(unlock), lock_script=Script(lock), tx_version=2)
            return (context.evaluate_core(quiet=True) and context.get_stack().to_stack() == [b"\x01"]
                    and context.alt_stack.to_stack() == [])

        start = perf_counter()
        require(evaluate(journal), f"bound official proof failed for role {role}")
        elapsed = (perf_counter() - start) * 1000
        require(not evaluate(opening), "OPEN journal accepted for the signed SETTLE outpoint")
        require(not evaluate(journal, proof=wrong_witness), "OPEN accumulator accepted for the BID frontier")
        different_root = journal[:136] + bytes([journal[136] ^ 1]) + journal[137:]
        require(not evaluate(different_root), "changed issuance root accepted")
        require(not evaluate(journal, proof=b""), "missing proof accepted")
        require(not evaluate(journal, spend_state=bytes([1 - role]) + state[1:]), "other role accepted")
        result["roles"].append({"role": role, "original_lock_bytes": len(coin.script),
                                "binding_inputs_bytes": len(script.push(journal)) + len(script.push(preimage))
                                + len(script.push(state)), "offline_eval_ms": round(elapsed, 3)})
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    args = ArgumentParser(description=__doc__)
    args.add_argument("--runar", required=True, type=Path)
    args.add_argument("--workspace", required=True, type=Path)
    run(**vars(args.parse_args()))
