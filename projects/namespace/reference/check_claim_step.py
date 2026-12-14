"""Run only the archived named owner STEP. No BASE evaluation or signing."""
from dataclasses import replace
import gzip
from hashlib import sha256

from cryptography.exceptions import InvalidSignature
from ecdsa import BadSignatureError

from claim_lineage import rules
from claim_step import owner_step, pushes
from claim_v11_fixture import ARCHIVE
from namespace_project.direct_fixed_lease import SIGHASH, script, tx
from offline_five import verify_input


def archived(group, index):
    with gzip.open(ARCHIVE / (group + ".hex.gz"), "rt") as stream:
        raw = bytes.fromhex(stream.readlines()[index])
    item = tx.Transaction.parse(raw)
    assert item.serialize() == raw
    return item


def main():
    settled = archived("base", 7)
    moved = archived("transfer", 0)
    funds = archived("funding", 12)
    prior = (ARCHIVE / "settle.bin").read_bytes()
    endpoint = (ARCHIVE / "endpoint.bin").read_bytes()
    policy = rules(batch=True)[0]["money"]
    old = settled.outputs[0]
    root = endpoint[8:44]  # independent fixture pin, no verified BASE receipt
    def check(candidate, **kw):
        return owner_step(prior, settled, candidate, funds, policy, root, **kw)

    step = check(moved)
    assert step.successor == endpoint and step.outpoint == prior[115:151]
    assert step.input_index == 0 and step.preimage[68:104] == step.outpoint
    assert step.successor[115:147] == moved.txid_wire()
    assert step.successor[151:183] == sha256(moved.outputs[0].serialize()).digest()
    assert all(step.scalars)
    assert step.digest.hex() == "d455647523a9d944705c3b011f3a8a5ec523e5412d2ae9ef2a09ae19a0243f53"
    claim = archived("claim", 0)
    assert claim.inputs[0].outpoint() == endpoint[115:151]
    assert claim.outputs[0] == moved.outputs[0]
    print("verified", settled.txid(), 0, "->", moved.txid(), 0)
    print("key", step.compressed_key.hex(), "ForkID digest", step.digest.hex(),
          "DER bytes", len(step.signature_der), "image bytes", len(step.preimage))

    def rejected(label, candidate, error, reason="", **kw):
        assert kw or candidate.txid() != moved.txid()
        try:
            check(candidate, **kw)
        except error as exc:
            assert reason in str(exc), str(exc)
            print("rejected", label, type(exc).__name__, str(exc))
        else:
            raise AssertionError(label)
        if not kw:
            try:
                verify_input(candidate, old, policy.lease_code, candidate.inputs[0].script)
            except (BadSignatureError, ValueError) as exc:
                print("independent Script rejection", type(exc).__name__, str(exc))
            else:
                raise AssertionError("Script accepted " + label)

    sponsor, intent, _ = pushes(moved.inputs[0].script)
    def rebuild(candidate, body):
        # Refresh every affected commitment except the original signature.
        image = tx.preimage_forkid(candidate, 0, old.value, policy.lease_code, SIGHASH)
        return candidate.with_script(0, b"".join(map(script.push, (sponsor, body, image))))

    first = moved.outputs[0]
    lock = bytearray(first.script)
    lock[35] ^= 1
    buyer = replace(moved, outputs=(replace(first, script=bytes(lock)), *moved.outputs[1:]))
    buyer = rebuild(buyer, intent[:1] + bytes(lock[35:91]) + intent[57:])
    rejected("new buyer with fresh preimage and txid", buyer, InvalidSignature)
    altered = intent[:-2] + bytes([intent[-2] ^ 1]) + intent[-1:]
    rejected("modified signature", rebuild(moved, altered), InvalidSignature)
    # Opposite parity is another valid compressed point, not malformed key syntax.
    signer = intent[:57] + bytes([intent[57] ^ 1]) + intent[58:]
    rejected("different signer", rebuild(moved, signer), ValueError, "controller")
    wrong = replace(moved.inputs[0], vout=1)
    disconnected = replace(moved, inputs=(wrong, moved.inputs[1]))
    rejected("different authenticated input", rebuild(disconnected, intent),
             ValueError, "disconnected transfer")
    rejected("wrong input index", moved, ValueError, "input layout", index=1)
    rejected("different payment", replace(moved, outputs=moved.outputs[:-1]),
             ValueError, "successor or funding")
    print("191-byte endpoint matched; host only, no recursive proof")


if __name__ == "__main__":
    main()
