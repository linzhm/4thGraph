"""Only the first table identity, without fixed challenge or file comparisons."""
from hashlib import sha256

from check_rc2_claim import PROOF, evaluate, flip, load, diff, script, tx
from rc2_const import PATH, builder, compile_identity, compile_claim


def main():
    print(diff.require_chain_gang_pin(PATH.parents[3] / "tools/requirements-chronicle.txt"))
    packet = PROOF.read_bytes()
    lease = load("transfer")[0].outputs[0]
    claim, = load("claim")
    image = tx.preimage_forkid(claim, 0, lease.value, lease.script[132:], 65)
    witness = claim.inputs[0].script
    assert witness.endswith(script.push(image))
    src = builder.ScriptBuilder.from_file(PATH)
    check = compile_identity()
    print("identity", len(check), sha256(check).hexdigest())
    diagnostic = src.emit("rc2-transcript-fields", b"", check)
    guarded = compile_claim()
    assert guarded == diagnostic + bytes.fromhex("0069")
    unlock = witness + script.push(lease.serialize()) + script.push(packet)
    assert evaluate(script.push(packet), check + bytes.fromhex("7551"), image)
    assert evaluate(unlock, diagnostic + lease.script, image)
    assert not evaluate(unlock, guarded + lease.script, image)
    for at in (138, 154, 180, 200, 212, 228, 261, 277, 302, 334, 374, 1151799, 8, 49, 89, 1152341+115*8):
        assert not evaluate(script.push(flip(packet, at)), check + bytes.fromhex("7551"), image), at
    balanced = bytearray(packet)
    for at, delta in ((1151799, 1), (1151816, -1)):
        word = int.from_bytes(packet[at:at+8], "little")
        balanced[at:at+8] = (word + delta).to_bytes(8, "little")
    assert not evaluate(script.push(bytes(balanced)), check + bytes.fromhex("7551"), image)
    assert not evaluate(witness + script.push(lease.serialize()) + script.push(flip(packet, 200)),
                        diagnostic + lease.script, image)
    # Unused next-row fraction awaits PCS authentication.
    assert evaluate(script.push(flip(packet, 406)), check + bytes.fromhex("7551"), image)
    print("ConstAir passed, 16 single edits and balanced terminals rejected, next fraction control passed, CLAIM closed")


if __name__ == "__main__":
    main()
