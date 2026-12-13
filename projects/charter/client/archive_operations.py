"""Recover portable operation inputs from the public Two-Slot Demo archive."""

import json
import lzma

from burn_receipt import BurnReceipt
from lifecycle import ACTIONS, POLICY_SCHEMA
from prepared_lifecycle_wire import (AUTH_BYTES, BLANK, BODY_BYTES, BURN, FROZEN, MINT, PROOF_BYTES,
                                     PROOF_FIELDS, REMAINDER, STATE_BYTES, TOKEN_HEAD, State, read_state)
from shared.transaction import Transaction


def first_push(code):
    if not code:
        raise ValueError("missing archive script push")
    opcode = code[0]
    if opcode > 78:
        raise ValueError("archive script does not begin with a data push")
    widths = {76: 1, 77: 2, 78: 4}
    width = widths.get(opcode, 0)
    length = int.from_bytes(code[1:1 + width], "little") if width else opcode
    end = 1 + width + length
    if end > len(code):
        raise ValueError("truncated archive script push")
    return code[1 + width:end], code[end:]


def state_spec(state):
    if state.kind == BLANK:
        return None
    return {"units": state.units, "owner": state.owner.hex()}


class ArchiveOperations:
    def __init__(self, archive):
        self.path = archive
        info = json.loads((archive / "summary.json").read_text())
        self.archive = json.loads(lzma.decompress((archive / "packets.json.xz").read_bytes()))
        key = json.loads((archive / "mint-300-proof.json").read_text())
        layout = info.get("layout", "shared" if info.get("share_funding_fragments") else "prefix")
        self.policy = {
            "schema": POLICY_SCHEMA, "network": "regtest", "chronicle_activation_height": 2,
            "asset": info["asset"], "layout": layout, "issuer": info["issuer"], "manager": info["manager"],
            "verifier_lock_sha256": info["verifier_lock_sha256"],
            "verification_key": {key_field: key[key_field] for key_field in (
                "protocol", "curve", "nPublic", "vk_alpha_1", "vk_beta_2", "vk_gamma_2", "vk_delta_2", "IC")},
        }
        self.transactions = {}
        self.heights = {}
        for row in self.archive["actions"].values():
            for packet in (row["payment"], *row["parents"]):
                tx = Transaction.parse(bytes.fromhex(packet["raw"]))
                self.transactions[tx.txid_wire()] = tx
                self.heights[tx.txid_wire()] = packet["height"]

    def request(self, name):
        packet = self.archive["actions"][name]["payment"]
        archived = Transaction.parse(bytes.fromhex(packet["raw"]))
        proof = json.loads((self.path / f"{name}-proof.json").read_text())
        body = bytes.fromhex(proof["statement"])[-BODY_BYTES:]
        action = next((key for key, ordinal in ACTIONS.items() if body[0] == ordinal), None)
        if action is None:
            raise ValueError("unknown archive action")
        request = {"companion": self.transactions[archived.inputs[0].txid].serialize().hex(),
                   "verifier": self.transactions[archived.inputs[1].txid].serialize().hex(), "inputs": []}
        for txin in archived.inputs[2:]:
            parent = self.transactions[txin.txid]
            spec = {"transaction": parent.serialize().hex(), "vout": txin.vout}
            if parent.outputs[txin.vout].script.startswith(TOKEN_HEAD):
                spec["companion"] = self.transactions[parent.inputs[0].txid].serialize().hex()
            request["inputs"].append(spec)

        states = [State.parse(body[i:i + STATE_BYTES]) for i in (2, 2 + STATE_BYTES)]
        if action == "issue":
            request.update(state_spec(states[1]), deposit_event=body[-32:].hex())
        elif action in ("freeze", "unfreeze"):
            request["slots"] = [i for i in (0, 1) if body[1] & (1 << i)]
        else:
            request["outputs"] = [state_spec(state) for state in states]
            if action == "burn":
                receipt = BurnReceipt.parse(archived.outputs[2])
                request["burn"] = {"recipient": receipt.recipient.hex(), "units": receipt.quantity, "fee": receipt.fee}

        offset = PROOF_FIELDS * (1 + PROOF_BYTES) - REMAINDER
        auth, _ = first_push(archived.inputs[1].script[offset:])
        if len(auth) != AUTH_BYTES or auth[70] != 0x41 or auth[141] != 0x41:
            raise ValueError("unexpected archive role signature encoding")
        approvals = {"roles": [auth[:70].hex(), auth[71:141].hex()], "funding": {}}
        for index, spec in enumerate(request["inputs"], 2):
            if "companion" not in spec:
                _, rest = first_push(archived.inputs[index].script)
                signed, _ = first_push(rest[1:])
                if rest[0] != 0x75 or signed[-1:] != b"\x41":
                    raise ValueError("unexpected archive funding signature encoding")
                approvals["funding"][str(index)] = signed[:-1].hex()
        context = {"spend_height": packet["height"], "input_heights": [self.heights[i.txid] for i in archived.inputs]}
        return action, request, approvals, context, proof, archived

    def receipt_inputs(self, name, action, request, tx, policy_digest):
        row = self.archive["actions"][name]
        headers = {"network": "regtest", "headers": self.archive["headers"][:row["tip"] + 1]}
        packet = {"network": "regtest", "payment": row["payment"], "parents": row["parents"]}
        if ACTIONS[action] == BURN:
            expectation = {"outpoint": tx.txid() + ":2", "burn": request["burn"]}
        else:
            vout = 1 if ACTIONS[action] == MINT else 0
            state = read_state(tx.outputs[vout], policy_digest)
            coin = state_spec(state)
            coin["kind"] = "frozen" if state.kind == FROZEN else "active"
            expectation = {"outpoint": f"{tx.txid()}:{vout}", "coin": coin}
        return headers, packet, expectation
