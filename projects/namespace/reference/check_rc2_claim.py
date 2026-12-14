"""Offline, signed v11 input and isolated rc2 Statement adapter. No proof acceptance."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from tx_engine import Context, Script

from check_v11_matrix import diff, load, native
from claim_abi import require_native
from claim_v11_fixture import ARCHIVE
from namespace_project.direct_fixed_source import SOURCE, builder
from namespace_project.path import script, tx

PROOF = ARCHIVE.parents[1] / "recursion-rc2/target/v11-fixed.outer.bin"
OFFSET = 1152341


def flip(data, index):
    return data[:index] + bytes([data[index] ^ 1]) + data[index+1:]


def evaluate(unlock, lock, image):
    context = Context(script=Script(unlock), lock_script=Script(lock), tx_version=2,
                      z=tx.hash256(image))
    return (context.evaluate(quiet=True) and context.stack.size() == 1
            and context.alt_stack.size() == 0)


def main():
    pin = diff.require_chain_gang_pin(Path(__file__).resolve().parents[3] /
                                      "tools/requirements-chronicle.txt")
    print("Chain-gang", pin)
    claim, = load("claim")
    parent, = load("transfer")
    parents = {p.txid_wire(): p for name in ("transfer", "child", "deposit", "funding")
               for p in load(name)}
    native("archived v11 without verifier", claim, [parents[i.txid] for i in claim.inputs])
    lease = parent.outputs[0]
    code = lease.script[132:]
    serialized = lease.serialize()
    image = tx.preimage_forkid(claim, 0, lease.value, code, 65)
    witness = claim.inputs[0].script
    assert witness.endswith(script.push(image)) and lease == claim.outputs[0]
    packet = PROOF.read_bytes()
    statement = (ARCHIVE / "endpoint.bin").read_bytes()
    assert len(statement) == 191
    words = b"".join(bytes([x]) + bytes(7) for x in statement)
    assert packet.count(words) == 1 and packet.index(words) == OFFSET
    build = builder.ScriptBuilder.from_file(SOURCE.parent / "claim-rc2.fth")
    decode = build.emit("rc2-decode", b"")
    fields = build.emit("rc2-fields", decode)
    sample = build.emit("rc2-sample", fields)
    guarded = build.emit("rc2-claim", b"")
    assert guarded == sample + bytes.fromhex("0069")
    # No signature checks in this probe. Show that the field comparator itself
    # rejects a substituted prevout, before both the file pin and owner check.
    def matches(img=image, raw=packet, output=serialized):
        unlock = script.push(img) + script.push(output) + script.push(raw)
        return evaluate(unlock, fields + bytes.fromhex("6c757551"), img)

    assert matches()
    copy = replace(parent, locktime=parent.locktime + 1)
    assert copy.outputs[0] == lease and copy.txid_wire() != parent.txid_wire()
    fake = replace(claim, inputs=(replace(claim.inputs[0], txid=copy.txid_wire()), *claim.inputs[1:]))
    fake_image = tx.preimage_forkid(fake, 0, lease.value, code, 65)
    assert not matches(img=fake_image)
    assert not matches(img=flip(image, 100))
    assert not matches(img=flip(image, len(image)-40))
    assert not matches(output=flip(serialized, 46))
    for i in (0, 8, 44, 76, 77, 83, 115, 147, 151, 183, 187):
        assert not matches(raw=flip(packet, OFFSET + 8*i)), i
    assert not matches(raw=flip(packet, OFFSET + 8*115 + 7))
    assert not matches(raw=flip(packet, OFFSET-8))
    assert not matches(raw=packet[:-1])
    print("Statement matched, rejected copied Lease at", copy.txid() + ":0",
          "and mutations of outpoint, outputs, fields and framing")
    # This is an isolated Script pair, not a modified funding transaction.
    # The original code separator and scriptCode follow the diagnostic prefix.
    def joined(prefix, raw):
        return evaluate(witness + script.push(serialized) + script.push(raw),
                        prefix + lease.script, image)

    assert joined(sample, packet)
    # The archived suffix must still reject a mismatched transaction digest.
    unlock = witness + script.push(serialized) + script.push(packet)
    assert not evaluate(unlock, sample + lease.script, fake_image)
    # A changed but still canonical cap passes this partial parser.
    for index in (0, 40, 121, 122, 1151790, 1151798, 1151917+8, 1151917+65):
        assert not matches(raw=flip(packet, index)), index
    prime = 2**64 - 2**32 + 1
    for index in (8, 49, 89, 1151799, 1151807):
        invalid = packet[:index] + prime.to_bytes(8, "little") + packet[index+8:]
        assert not matches(raw=invalid), index
    for row in range(7):
        for coord in (0, 8):
            assert not matches(raw=flip(packet, 1151799 + row*17 + coord))
    print("three cap encodings, seven degrees and D2 zero sum OK, 14 terminal mutations rejected")
    # Preserving the sum does not prove a lookup opening. Keep this control
    # separate from the file-integrity pin and from the disabled spend gate.
    balanced = bytearray(packet)
    for index, delta in ((1151799, 1), (1151816, -1)):
        value = int.from_bytes(balanced[index:index+8], "little")
        balanced[index:index+8] = ((value + delta) % prime).to_bytes(8, "little")
    assert matches(raw=bytes(balanced))
    assert not joined(guarded, bytes(balanced))
    wrong = flip(packet, 8)
    assert matches(raw=wrong)  # Statement alone cannot authenticate a proof.
    assert not joined(sample, wrong)
    assert not joined(guarded, packet)
    assert not joined(guarded, wrong)
    try:
        require_native(code, parents[claim.inputs[1].txid].outputs[claim.inputs[1].vout].script)
    except NotImplementedError:
        pass
    else:
        raise AssertionError("revisit verifier status")
    print("diagnostic prefix + Lease suffix OK, damaged body rejected by file pin only")
    print("guarded script rejects both, native verifier unavailable",
          len(guarded), sha256(guarded).hexdigest())


if __name__ == "__main__":
    main()
