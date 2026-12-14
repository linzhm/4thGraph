"""Local script evaluation for the opt-in five-character fixture."""
from dataclasses import replace
from hashlib import sha256

from ecdsa import SECP256k1, VerifyingKey, util

from namespace_project._origin import load_fourthgraph
from namespace_project.path import script, tx

vm = load_fourthgraph("fourthgraph.bsv.evaluate")


def verify_input(candidate, previous, code, witness, index=0):
    digest = tx.hash256(tx.preimage_forkid(candidate, index, previous.value, code, 0x41))

    def checksig(signature, public):
        key = VerifyingKey.from_string(public, curve=SECP256k1)
        return signature[-1] == 0x41 and key.verify_digest(signature[:-1], digest, sigdecode=util.sigdecode_der)

    stack, alt = vm.evaluate(witness + previous.script, checksig=checksig)
    if stack != [b"\x01"] or alt:
        raise ValueError("expected clean successful covenant stack")


def path_witness(path, parent, vout, candidate, char):
    previous = parent.outputs[vout]
    ordinal, _, child = path.state(previous).expand(char)
    free = path.free_output.serialize() if len(child.prefix) >= 5 and char != "-" else b""
    image = tx.preimage_forkid(candidate, 0, previous.value, path.code, 0x41)
    witness = script.push(candidate.inputs[1].outpoint()) + script.number(ordinal) + script.push(free) + script.push(image)
    return witness


def check_path(path, parent, vout, candidate, char):
    previous = parent.outputs[vout]
    _, _, child = path.state(previous).expand(char)
    verify_input(candidate, previous, path.code, path_witness(path, parent, vout, candidate, char))
    # Recompute the preimage for each malformed output set.
    if len(child.prefix) == 4:
        outputs = (path.free_output,) + candidate.outputs
    elif len(child.prefix) == 5:
        renamed = replace(child, prefix=b"monex")
        if renamed == child:
            renamed = replace(child, prefix=b"money")
        outputs = candidate.outputs[:-1] + (path.path(renamed),)
    else:
        return
    bad = replace(candidate, outputs=outputs)
    proof = path_witness(path, parent, vout, bad, char)
    try:
        verify_input(bad, previous, path.code, proof)
    except vm.ScriptError as exc:
        if "EQUALVERIFY" not in str(exc):
            raise
    else:
        raise ValueError("accepted premature Free or substituted child")


def claim(policy, auction, free, sponsor, holder, zone, fee, occupied):
    from namespace_project.direct_fixed_delivery import free_output, _lease_output, _prepare

    if free.outputs[0] != free_output(policy) or sponsor.outputs[10].value != fee:
        raise ValueError("expected the selected Free and exact miner fee")
    source = tx.Input(free.txid_wire(), 0)
    payload = holder + zone
    origin = sha256(policy.domain + source.outpoint()).digest()

    def build(delivery):
        candidate = tx.Transaction((source, tx.Input(sponsor.txid_wire(), 10)), (_lease_output(policy, delivery),))
        witness = _prepare(policy, candidate, free, sponsor, sponsor.outputs[10], (payload,), fee)[1][0]
        return candidate, witness

    candidate, witness = build(origin + payload)
    req = auction.request(free.serialize(), sponsor.serialize(), candidate, 0, None, fee, fee, path="open")
    prepared = auction.prepare(req, free, sponsor, candidate, 0)
    if auction.witness(req, prepared) != witness or prepared["fee_sats"] != fee:
        raise ValueError("claim witness or fee mismatch")
    verify_input(candidate, free.outputs[0], policy.auction_code, witness)
    for changed in (bytes(32) + payload, origin + bytes(20) + zone):
        bad, proof = build(changed)
        try:
            verify_input(bad, free.outputs[0], policy.auction_code, proof)
        except vm.ScriptError as exc:
            if "EQUALVERIFY" not in str(exc):
                raise
        else:
            raise ValueError("accepted changed origin or mismatched holder")
    for previous in occupied:
        wrong = replace(candidate, inputs=(tx.Input(previous.txid_wire(), 0), candidate.inputs[1]))
        request = auction.request(previous.serialize(), sponsor.serialize(), wrong, 0, None, fee, fee, path="open")
        result = auction.host.call("prepare_spend", request)
        if result.get("status") != "NoMatch":
            raise ValueError(f"expected rejection of non-Free source: {result}")
    return candidate, prepared["status"]

def check_auction_only(policy, auction, free, sponsor, opening, bid, settlement, owner, zone):
    """Check each actual covenant input and try the retired v2 payload."""
    from namespace_project.direct_fixed_delivery import _lease_output, _prepare

    parent = free
    for spend in (opening, bid, settlement):
        candidate = spend.transaction
        if any(output.value <= 0 for output in candidate.outputs):
            raise ValueError("zero-valued auction output")
        for i, proof in enumerate(spend.covenant_script_sigs):
            previous = candidate.inputs[i]
            if previous.txid != parent.txid_wire():
                raise ValueError("disconnected auction")
            verify_input(candidate, parent.outputs[previous.vout], policy.auction_code, proof, i)
        parent = candidate

    source = opening.transaction.inputs[0]
    origin = sha256(policy.domain + source.outpoint()).digest()
    payload = owner + zone
    bypass = tx.Transaction((source, tx.Input(sponsor.txid_wire(), 10)), (_lease_output(policy, origin + payload),))
    request = auction.request(free.serialize(), sponsor.serialize(), bypass, 0, None, 5000, 5000, path="open")
    if auction.host.call("prepare_spend", request).get("status") != "InvalidSuccessor":
        raise ValueError("expected rejection of direct Lease")
    witness = _prepare(policy, bypass, free, sponsor, sponsor.outputs[10], (payload,), 5000)[1][0]
    try:
        verify_input(bypass, free.outputs[0], policy.auction_code, witness)
    except vm.ScriptError as exc:
        if "NUMEQUALVERIFY" not in str(exc):
            raise
    else:
        raise ValueError("Script accepted retired claim")
