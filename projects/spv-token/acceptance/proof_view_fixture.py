"""Check proof-independent transaction bytes through the existing test ABI."""

from dataclasses import replace
from hashlib import sha256
import json

from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, hash256, preimage_forkid
from fourthgraph.workflow.project_contract import ProjectContract, checked_file

from lifecycle_profile import digest, require, selected_opening


MODE = 0x41  # SIGHASH_ALL | FORKID
TEST_PROFILE = "groth16-bls12-381-four-input-cofactor-test-v1"
VIEW_FIELDS = ("policy_hash_hi128", "policy_hash_lo128", "forkid_all_digest_hi128", "forkid_all_digest_lo128")


def check_proof_view(manifest, manifest_sha256, policy):
    host = ProjectContract(manifest, manifest_sha256)
    rule = host.package["paths"].get("verify")
    require(host.package.get("approval") == "test-only" and host.package["profile"] == TEST_PROFILE
            and rule == {"mode": MODE, "script_code_offset": 0, "signatures": 0,
                         "authorizations": ["groth16-proof-packet"]},
            "expected the standalone four-limb test verifier and its existing verify path")
    template = checked_file(manifest.resolve().parent, host.package["template"])
    layout = json.loads(template.read_bytes())["authorization_layout"]
    require(layout == {"proof_and_auxiliary_bytes": 1248, "public_codec": "unsigned-le128",
                       "public_arity": 4, "public_packet_bytes": 64},
            "unexpected test verifier packet layout")

    verifier_parent = Transaction((Input(b"\x11" * 32, 0),), (Output(2500, host.template),))
    business_parent = Transaction((Input(b"\x22" * 32, 0),), (Output(1500, asm("OP_1")),))
    other_parent = replace(business_parent, locktime=1)
    business_input = Input(business_parent.txid_wire(), 0)
    draft = Transaction(
        (Input(verifier_parent.txid_wire(), 0), business_input),
        (Output(2400, asm("OP_1")), Output(1000, asm("OP_2"))),
    )
    prevout = verifier_parent.outputs[0]
    recognition = host.recognize(verifier_parent, 0)
    require(recognition["status"] == "Match", "test verifier must recognize the exact previous lock")
    prepared = host.prepare(verifier_parent, draft, 0, "verify")
    view = bytes.fromhex(prepared["digest"])
    require(prepared["candidate"] == sha256(draft.serialize()).hexdigest(), "unexpected ABI draft identity")

    policy_digest = digest(policy)
    packed = bytes.fromhex(policy_digest) + view
    limbs = [int.from_bytes(packed[offset:offset + 16], "big") for offset in range(0, len(packed), 16)]
    public_packet = b"".join(limb.to_bytes(16, "little") for limb in limbs)
    filler = bytes(layout["proof_and_auxiliary_bytes"])
    request = {**host.request(verifier_parent, draft, 0, "verify"), "prepared": prepared,
               "authorizations": [(filler + public_packet).hex()]}
    assembled = host.call("assemble_unlock", request)
    require(assembled["status"] == "Assembled", "test verifier did not frame the inert packet")
    unlock = bytes.fromhex(assembled["unlock"])
    require(unlock == push(filler) + push(public_packet), "unexpected proof or public byte framing")
    with_proof = draft.with_script(0, unlock)
    filled = with_proof.with_script(1, push(b"inert-business-witness"))

    def preimage(tx):
        return preimage_forkid(tx, 0, prevout.value, prevout.script, MODE)

    require(preimage(draft).hex() == prepared["preimage"] and hash256(preimage(draft)) == view,
            "ABI and reference ForkID ALL views disagree")
    require(preimage(with_proof) == preimage(filled) == preimage(draft)
            and len({draft.txid(), with_proof.txid(), filled.txid()}) == 3,
            "filling each witness must preserve the view and change the wire txid")
    require(sha256(filled.serialize()).hexdigest() != prepared["candidate"],
            "the filled wire must differ from the host's draft identity")

    mutations = {
        "other_input_outpoint": replace(draft, inputs=(draft.inputs[0], Input(other_parent.txid_wire(), 0))),
        "other_input_sequence": replace(draft, inputs=(draft.inputs[0], replace(business_input, sequence=0xFFFFFFFE))),
        "other_output_lock": replace(draft, outputs=(draft.outputs[0], Output(1000, asm("OP_3")))),
        "other_output_amount": replace(draft, outputs=(draft.outputs[0], Output(999, draft.outputs[1].script))),
    }
    controls = {}
    for name, tx in mutations.items():
        changed = host.prepare(verifier_parent, tx, 0, "verify")
        require(changed["digest"] == hash256(preimage(tx)).hex() and changed["digest"] != prepared["digest"],
                f"{name} must change the ABI and reference view")
        controls[name] = {"txid": tx.txid(), "view_sha256d": changed["digest"]}

    proof = policy["proof"]
    domain = proof["receipt_hash_domain"].encode() + bytes.fromhex(proof["receipt_hash_domain_terminator"])
    openings = [selected_opening(tx, 0) for tx in (draft, filled)]
    receipt_digests = [sha256(domain + opening).hexdigest() for opening in openings]
    require(openings[0][:32] != openings[1][:32] and openings[0][32:] == openings[1][32:],
            "the detached opening must track the changed txid while keeping the selected output")
    require(receipt_digests[0] != receipt_digests[1], "the detached receipt digest must change with the txid")
    return {
        "schema": "4thgraph.spv-token.proof-view-experiment/1",
        "scope": "host ABI and transaction bytes only; synthetic witness contents",
        "abi": host.package["abi"],
        "policy_sha256": policy_digest,
        "manifest_sha256": manifest_sha256,
        "mode": MODE,
        "selected_input": Outpoint(verifier_parent.txid_wire(), 0).text(),
        "other_input": Outpoint(business_parent.txid_wire(), 0).text(),
        "substitute_input": Outpoint(other_parent.txid_wire(), 0).text(),
        "selected_prevout_script_sha256": sha256(prevout.script).hexdigest(),
        "selected_prevout_sats": prevout.value,
        "prepared_candidate_sha256": prepared["candidate"],
        "proof_view_sha256d": prepared["digest"],
        "view_after_witness_sha256d": hash256(preimage(filled)).hex(),
        "txid_after_verifier_witness": with_proof.txid(),
        "proposed_limb_names": VIEW_FIELDS,
        "proposed_public_limbs": [str(limb) for limb in limbs],
        "inert_verifier_witness_bytes": len(unlock),
        "mutations": controls,
        "detached_receipt_profile": proof["profile"],
        "wire_examples": {
            label: {
                "txid": tx.txid(),
                "wire_sha256": sha256(tx.serialize()).hexdigest(),
                "bytes": len(tx.serialize()),
                "selected_outpoint": Outpoint(tx.txid_wire(), 0).text(),
                "selected_output_sha256": opening[36:].hex(),
                "detached_receipt_digest": receipt_digest,
            }
            for label, tx, opening, receipt_digest in zip(
                ("draft", "witness_filled_inert"), (draft, filled), openings, receipt_digests, strict=True)
        },
        "token_script_authentication": "not_implemented",
        "groth16_verification": "not_run",
        "chain_observation": "not_run",
        "status": "passed",
    }
