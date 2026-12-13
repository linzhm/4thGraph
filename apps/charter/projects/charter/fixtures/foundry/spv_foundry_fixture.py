"""Inert SPV Token split material for the shared Foundry fixture."""

from hashlib import sha256
import json
from pathlib import Path

import foundry_signing
from foundry_signing import TransferSigningMaterial, transfer_signing_adapter
from shared.script import asm, push
from shared.token_foundry import AdapterPin
from shared.transaction import Input, Output, Transaction, preimage_all


def split_material(stage):
    # Public-only fixture bytes and synthetic prevouts. These scripts are never executed.
    holder, sponsor, recipient = (bytes([2]) + bytes([value]) * 32 for value in (0x11, 0x22, 0x33))
    code = asm("OP_1")
    suffix = push(sponsor) + asm("OP_CHECKSIGVERIFY")
    payment = push(recipient + bytes([stage["outputs"]["payment"]])) + asm("OP_CODESEPARATOR") + code
    change = push(holder + bytes([stage["outputs"]["change"]])) + asm("OP_CODESEPARATOR") + code
    transaction = Transaction((Input(bytes([0x44]) * 32, 0), Input(bytes([0x55]) * 32, 1)),
                              (Output(700, payment), Output(1200, change)))
    preimages = preimage_all(transaction, 0, 2000, code), preimage_all(transaction, 1, 1000, suffix)
    policy_digest = sha256(b"token-foundry/spv-token/inert-split/1").digest()
    return TransferSigningMaterial(policy_digest, transaction, holder, sponsor, preimages)


def split_signing_probe(stage):
    fixture = json.loads(Path(__file__).with_name("spv_foundry_split.json").read_text(encoding="utf-8"))
    material = split_material(stage)
    artifact_digest = sha256(Path(foundry_signing.__file__).read_bytes()).hexdigest()
    approved = AdapterPin("spv-token", fixture["profile_sha256"], fixture["artifact_sha256"])
    loaded = AdapterPin("spv-token", material.policy_digest.hex(), artifact_digest)
    adapter = transfer_signing_adapter(approved, loaded)
    return adapter, {"material": material}, {"signing": fixture["signing"]}
