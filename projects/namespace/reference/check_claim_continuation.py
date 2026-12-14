"""Offline incremental checks only. No receipt verifier, guest invocation or signing."""
import argparse
from dataclasses import replace
import gzip
from hashlib import sha256
import json
from pathlib import Path
from struct import pack

from claim_abi import lineage_bytes
from claim_lineage import rules
from namespace_project.path import tx
from namespace_project.single_claim import identity, lease_state
from offline_five import verify_input
from offline_path_terminal import replay

FIX = Path(__file__).parent / "fixtures"
RECEIPT = "2741cd277548e979506fd2b5609982049f5ed4dce23d8b069a2061a0d143aa66"


def point(t):
    return tx.Input(t.txid_wire(), 0).outpoint()


def archived(receipt):
    data = json.loads(gzip.decompress((FIX / "claim-v8-edges.json.gz").read_bytes()))
    j, alternate = (bytes.fromhex(data[k]) for k in ("journal487", "journal488"))
    assert len(j) == len(alternate) == 584 and j[:8] == b"YNSDIR08"
    assert sha256(j).hexdigest() == "25e0b373f10d31e8ba93f80ec7ab14fe8603c8114d63969333ead94ea9d602eb"
    assert sha256(alternate).hexdigest() == "c87963b95ed7246212e130c033f958b42340fecc5fb3d10121cdbed1b6bf8a13"
    assert j[8:40] != alternate[8:40] and j[40:] == alternate[40:]
    if receipt:
        raw = receipt.read_bytes()
        assert len(raw) == 224394 and sha256(raw).hexdigest() == RECEIPT
        assert raw[222857:222857+584] == j
        print("pinned receipt contains exact #487 journal (byte comparison only)")
    assert sha256(b"ab").digest() == j[436:468] and j[504:516] == pack("<III",20,0,8)
    heads = [tx.Transaction.parse(bytes.fromhex(s)) for s in [data["settle"], *data["steps"]]]
    settled = heads[0]
    assert j[244:276] == settled.txid_wire() and point(settled) == heads[1].inputs[0].outpoint()
    assert settled.outputs[0].script[3:87] == j[276:360]
    context = (b"4thgraph/namespace/history-input/test-v1\0" + j[72:104] + b"\x02ab"
               + j[136:172] + j[468:504] + j[276:308] + point(settled)
               + tx.hash256(settled.outputs[0].serialize()))
    for depth, (head, expected) in enumerate(zip(heads, data["statements"], strict=True)):
        output = head.outputs[0]
        assert sha256(output.script[132:]).digest() == j[516:548]
        assert output.script[3:35] == j[276:308]
        assert int.from_bytes(output.script[87:91], "little") == (20,20,20,30)[depth]
        prefix = sha256(context + pack("<I", depth)).digest()
        assert prefix + point(head) + tx.hash256(output.serialize()) == bytes.fromhex(expected)
        if depth:
            prev = heads[depth-1]
            assert head.inputs[0].outpoint() == point(prev)
            verify_input(head, prev.outputs[0], prev.outputs[0].script[132:], head.inputs[0].script)
    print("ab SETTLE -> UPDATE -> TRANSFER -> RENEW", [t.txid() for t in heads])
    return j, settled


def transfer_source(base, settled, moved, policy, approved_root):
    """Conditional on a verified issuance statement. This function cannot establish that premise."""
    if len(base) != 191 or base[:8] != b"YNSLIN01":
        raise ValueError("wrong checkpoint version")
    old = settled.outputs[0]
    domain, name, origin = identity(old)
    initial = lease_state(policy, old)
    if (base[8:44] != approved_root or domain != policy.domain or name != b"money." or
            base[44:115] != domain + b"\x06" + name + origin or
            base[115:151] != point(settled) or base[151:183] != sha256(old.serialize()).digest() or
            base[183:] != pack("<II", initial.credits, initial.credits) or initial.credits != 52500):
        raise ValueError("different issuance checkpoint")
    if moved.inputs[0].outpoint() != point(settled):
        raise ValueError("disconnected transfer")
    return old


def transfer_endpoint(base, settled, moved, policy, approved_root):
    old = transfer_source(base, settled, moved, policy, approved_root)
    replay(policy, "lease", settled, moved)
    new = moved.outputs[0]
    if identity(new) != identity(old):
        raise ValueError("different Lease identity")
    return base[:115] + point(moved) + sha256(new.serialize()).digest() + base[183:187] + pack(
        "<I", lease_state(policy, new).credits)


def continue_transfer(base, settled, moved, claim, policy, approved_root):
    endpoint = transfer_endpoint(base, settled, moved, policy, approved_root)
    if claim.inputs[0].outpoint() != point(moved) or claim.outputs[0] != moved.outputs[0]:
        raise ValueError("different CLAIM endpoint")
    return endpoint


def check_named_batch(settled, moved, claim, policy):
    """Test an unproved base from the isolated batch, against independently pinned final bytes."""
    pins = json.loads((FIX / "claim-abi.json").read_text())
    target = bytes.fromhex(pins["v11"]["public_hex"])
    old = settled.outputs[0]
    domain, name, origin = identity(old)
    term = lease_state(policy, old).credits
    base = (b"YNSLIN01" + target[8:44] + domain + bytes([len(name)]) + name + origin
            + point(settled) + sha256(old.serialize()).digest() + pack("<II", term, term))
    assert continue_transfer(base, settled, moved, claim, policy, target[8:44]) == target


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--receipt", type=Path)
    j, legacy = archived(parser.parse_args().receipt)
    pins = json.loads((FIX / "claim-abi.json").read_text())
    for version in ("v10", "v11"):
        public = bytes.fromhex(pins[version]["public_hex"])
        assert j[136:172] != public[8:44] and j[72:104] != public[44:76]
        assert j[436:468] != sha256(public[77:83]).digest() and j[276:308] != public[83:115]
        assert j[516:548].hex() != pins[version]["lease_code_sha256"]
        assert j[504:508] != public[183:187]
    def read(name, index):
        with gzip.open(FIX / "claim-v10" / (name + ".hex.gz")) as stream:
            return tx.Transaction.parse(bytes.fromhex(stream.readlines()[index].decode()))
    settled, moved, claim = read("history",7), read("history",-1), read("claim",0)
    policy = rules()[0]["money"]
    base = lineage_bytes(json.loads((FIX / "claim-v10/issued.json").read_text()))
    target = bytes.fromhex(pins["v10"]["public_hex"])
    assert continue_transfer(base, settled, moved, claim, policy, target[8:44]) == target
    copy = replace(moved, inputs=(replace(moved.inputs[0], txid=b"X"*32), moved.inputs[1]))
    changed = [(base[:i] + bytes([base[i]^1]) + base[i+1:], settled, moved, claim)
               for i in (8,44,77,83,115,151,183,187)]
    for args in [*changed, (j, legacy, moved, claim), (base, settled, copy, claim),
                 (base, settled, moved, replace(claim, inputs=(replace(claim.inputs[0], vout=1), *claim.inputs[1:])))]:
        try:
            continue_transfer(*args, policy, target[8:44])
        except ValueError as exc:
            print("rejected", exc)
        else:
            raise AssertionError("accepted disconnected history")
    print("v10 conditional continuation", sha256(target).hexdigest())


if __name__ == "__main__":
    main()
