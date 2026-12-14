"""Target one archived OPEN pair. Local Script execution and fixture availability are separate."""
from dataclasses import replace
import gzip
from hashlib import sha256
from struct import pack

from claim_lineage import parse_history, rules
from claim_v11_fixture import ARCHIVE
from namespace_project.direct_fixed_bid import (
    _decode_table, _encode_table, _pair_state, artifacts, prepare_bid, script, tx,
)
from namespace_project.direct_fixed_delivery import prepare_settle
from offline_five import verify_input, vm
from offline_path_terminal import FEES, sponsor, witnessed
from offline_registration import advance


def main(native=None):
    policy = rules(batch=True)[0]["money"]
    with gzip.open(ARCHIVE / "base.hex.gz") as stream:
        opened, original = parse_history(stream.read(8388609))[-2:]
    state, price, gate = _pair_state(opened, policy)
    assert (price, gate) == (6400, 114)
    table = _encode_table([(state[33:53], price)])
    bidder, zone = b"\x22"*20, b"\x33"*32
    print("OPEN", opened.txid())

    def bid(amount):
        return prepare_bid(policy, opened.serialize(), sponsor(opened, amount).serialize(), 0, table,
                           bidder=bidder, zone=zone, quote=amount, prefix_payees=policy.prefix_payees, **FEES)

    def pair(label, raw, parents, payloads, expected):
        # Bind every altered candidate to fresh ForkID ALL images of its actual parents.
        accepted = []
        complete = raw
        for i, parent in enumerate(parents):
            prev = parent.outputs[i]
            assert raw.inputs[i].outpoint() == tx.Input(parent.txid_wire(), i).outpoint()
            image = tx.preimage_forkid(raw, i, prev.value, policy.auction_code, 65)
            unlock = script.push(raw.inputs[2].outpoint()) + script.push(payloads[i]) + script.push(image)
            if native is not None:
                complete = complete.with_script(i, unlock)
                continue
            try:
                verify_input(raw, prev, policy.auction_code, unlock, i)
            except vm.ScriptError as exc:
                print(label, i, str(exc))
                accepted.append(False)
            else:
                accepted.append(True)
        if native is not None:
            return native(label, complete, parents, expected)
        assert accepted == [expected, expected], (label, accepted)

    prepared = bid(6800)
    raised = witnessed(policy, opened, prepared)
    assert _pair_state(raised, policy)[1:] == (6800, gate) and raised.locktime == 0
    print("minimum BID", raised.txid(), [o.value for o in raised.outputs])
    try:
        bid(6799)
    except ValueError as exc:
        assert "1/16" in str(exc)
    else:
        raise AssertionError("low quote passed builder")

    candidate = prepared.transaction
    payloads = [bytes.fromhex(list(artifacts.script_listing(w))[1]["data_hex"])
                for w in prepared.covenant_script_sigs]
    pair("minimum", candidate, (opened, opened), payloads, True)

    # The two quotes have the same six prefix deltas. Rebuild the table, pair,
    # sponsor and final reward so that only the price threshold is violated.
    assert [o.value for o in candidate.outputs[2:]] == [6400] + [7]*6 + [358]
    rows, total = _decode_table(prepared.successor_table)
    lowered = _encode_table([(k, 6799 if k == bidder else v) for k,v in rows])
    descriptor = sha256(lowered).digest() + pack("<Q", total-1)
    outputs = list(candidate.outputs)
    for i in range(2):
        lock = outputs[i].script
        outputs[i] = replace(outputs[i], script=lock[:87]+pack("<Q",6799)+lock[95:99]+descriptor+lock[139:])
    outputs[-1] = replace(outputs[-1], value=357)
    low = replace(candidate, outputs=tuple(outputs),
                  inputs=(*candidate.inputs[:2], tx.Input(sponsor(opened,6799).txid_wire(),0)))
    assert sum(o.value for o in low.outputs) == 22000+6799
    common = bidder + zone + pack("<Q",6799) + descriptor
    pair("low", low, (opened,opened), [common+payloads[0][100:], common+outputs[-1].serialize()], False)
    for index, label in ((2,"redirect compensation"), (3,"redirect prefix")):
        outputs = list(candidate.outputs)
        outputs[index] = replace(outputs[index], script=outputs[4].script)
        assert outputs[index] != candidate.outputs[index]
        pair(label, replace(candidate, outputs=tuple(outputs)), (opened,opened), payloads, False)

    def settle(parent):
        prep = prepare_settle(policy, parent.serialize(), sponsor(parent,0).serialize(), 0, **FEES)
        return witnessed(policy, parent, prep)

    old, current = settle(opened), settle(raised)
    assert old == original and old.locktime == current.locktime == 113
    assert [i.sequence for i in current.inputs[:2]] == [0xfffffffe]*2
    assert current.outputs[0].script[35:55] == bidder
    empty = (b"", b"")
    pair("earlier locktime", replace(current,locktime=112), (raised,raised), empty, False)
    pair("old winner", replace(current,outputs=old.outputs), (raised,raised), empty, False)
    mixed = replace(current, inputs=(current.inputs[0],old.inputs[1],current.inputs[2]))
    pair("mixed slots", mixed, (raised,opened), empty, False)

    if native is not None:
        return raised, current

    # Give the stale spend its own still-available fee output. Only the old
    # auction slots should be missing after BID. Both old Scripts passed above.
    points = lambda raw: {(i.txid,i.vout) for i in raw.inputs}
    live = points(raised) | points(old) | points(current)
    live.difference_update({(raised.txid_wire(), i) for i in (0,1)})
    advance(live, raised)
    assert points(old)-live == {(opened.txid_wire(), i) for i in (0,1)}
    try:
        advance(live, old)
    except ValueError as exc:
        assert "spent fixture input" in str(exc)
    else:
        raise AssertionError("stale SETTLE passed fixture view")
    advance(live, current)
    print("intact old SETTLE passes Script, spent pair rejected by fixture view")
    print("current SETTLE", current.txid(), "fixed gate", gate, "chain timing unknown")


if __name__ == "__main__":
    main()
