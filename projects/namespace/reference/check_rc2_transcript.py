"""Targeted native comparison. No outer proof generation or host proof verification."""
from hashlib import sha256


from check_rc2_claim import PROOF, OFFSET, evaluate, flip, load, diff, script, tx
from rc2_transcript import ROOT, SOURCE, builder, _challenge_script, trusted_profile, compile_claim


def main():
    print("engine", diff.require_chain_gang_pin(ROOT.parents[3] / "tools/requirements-chronicle.txt"))
    packet = PROOF.read_bytes()
    profile = trusted_profile()
    print("building", flush=True)
    replay = _challenge_script(profile)
    print("challenge Script", len(replay), sha256(replay).hexdigest(), flush=True)
    lease = load("transfer")[0].outputs[0]
    claim, = load("claim")
    image = tx.preimage_forkid(claim, 0, lease.value, lease.script[132:], 65)
    witness = claim.inputs[0].script
    assert witness.endswith(script.push(image))
    source = builder.ScriptBuilder.from_file(SOURCE.parent / "rc2-poseidon.fth")
    guarded = compile_claim()
    print("guarded", len(guarded), sha256(guarded).hexdigest())
    # Run comparison before parsing fields and without rc2-sample file digest.
    # Diagnostic tail discards the packet digest after the actual checks.
    diagnostic = source.emit("rc2-transcript-fields", b"", replay)
    assert guarded == diagnostic + bytes.fromhex("0069")
    unlock = witness + script.push(lease.serialize()) + script.push(packet)
    assert evaluate(unlock, diagnostic + lease.script, image)
    assert not evaluate(unlock, guarded + lease.script, image)
    print("matched lookup pair, folding alpha and zeta", profile["challenges"])

    def challenge_only(raw, program=replay):
        return evaluate(script.push(raw), program + bytes.fromhex("7551"), image)

    for at in (OFFSET+115*8, 8, 49, 89):
        assert not challenge_only(flip(packet, at)), at
    foreign = dict(profile, pre=[profile["pre"][0]^1, *profile["pre"][1:]])
    assert not challenge_only(packet, _challenge_script(foreign))
    balanced = bytearray(packet)
    for at, delta in ((1151799, 1), (1151816, -1)):
        word = int.from_bytes(packet[at:at+8], "little")
        balanced[at:at+8] = (word + delta).to_bytes(8, "little")
    assert not challenge_only(bytes(balanced))
    # This replay stops before PCS and does not bind arbitrary opening bytes.
    assert challenge_only(flip(packet, 200))
    print("rejected wrong txid, three caps wrong preprocessing and balanced terminal edits. Opening control still passes.")


if __name__ == "__main__":
    main()
