"""Offline two-share experiment. No compressed proof or chain verification."""
from dataclasses import replace
from claim_lineage import BASE, compile_profile, load_deploy, rules, verify_lineage, statement
from namespace_project._fixture import _key, sign_digest
from namespace_project.path import PathState, script, tx
from namespace_project.single_claim import edge, payments, lease_state
from namespace_project.direct_fixed_delivery import prepare_open, prepare_settle
from namespace_project.direct_fixed_lease import prepare_lease
from offline_transfer import prepare
from offline_path_cli import checked_edge
from offline_path_terminal import opening, sponsor, witnessed, FEES
from offline_five import verify_input, vm


def history(policies, path):
    seller, buyer = _key(1), _key(2)
    parent = tx.Transaction((tx.Input(b"R"*32, 0),), (path.path(PathState()),))
    rows = [parent]
    index = 0
    for i in range(1, 9):
        name = "moneygod"[:i]
        parent = checked_edge(edge(path, policies, name), parent, index, name[-1])
        rows.append(parent)
        index = len(parent.outputs)-1
        if name in policies:
            policy = policies[name]
            sale = opening(policy, parent, prepare_open, seller[2], b"Z"*32, 6400, 114 if i == 5 else 130)
            rows.extend([sale, witnessed(policy, sale, prepare_settle(
                policy, sale.serialize(), sponsor(sale, 0).serialize(), 0, **FEES))])
    old = rows[7]
    move = prepare(prepare_lease, policies["money"], old, sponsor(old, 2000), 0, seller[1], buyer[2], 5000)
    rows.append(move.assemble(lambda *a: sign_digest(seller[0], a[-1]), lambda *a: b"\x00").with_script(1,b""))
    return rows


def build(policy, parent, shares):
    old = parent.outputs[0]
    owner = lease_state(policy, old).owner
    inputs = (tx.Input(parent.txid_wire(), 0), *(tx.Input(t.txid_wire(), n) for t,n in shares),
              tx.Input(sponsor(parent, 0).txid_wire(), 0))
    if len(inputs) != 4 or len({i.outpoint() for i in inputs}) != 4:
        raise ValueError("expected two distinct shares")
    total = sum(source.outputs[index].value for source, index in shares)
    return tx.Transaction(inputs, (old, tx.Output(total, payments.p2pkh_lock(owner))))


def check(*, abi_only=False, export_inputs=False):
    policies, path = rules(batch=True)
    rows = history(policies, path)
    policy, parent, sale = policies["money"], rows[-1], rows[11]
    # Second UTXO funded directly in the isolated fixture, no second OPEN of the same Free.
    def deposit(lock):
        return tx.Transaction((tx.Input(b"D"*32, 0),), (tx.Output(100, lock),))

    second = deposit(sale.outputs[7].script)
    shares = ((sale, 7), (second, 0))
    raw = build(policy, parent, shares)
    buyer = _key(2)

    def spend(raw, lease, selected, action=9, *, sponsor_only=False):
        tail = b"".join(i.outpoint() for i in raw.inputs[1:])
        image = tx.preimage_forkid(raw, 0, lease.outputs[0].value, policy.lease_code, 65)
        payload = bytes([action])+bytes(56)+buyer[1]+sign_digest(buyer[0], tx.hash256(image))
        auth = script.push(tail[-36:] if sponsor_only else tail)+script.push(payload)+script.push(image)
        verify_input(raw, lease.outputs[0], policy.lease_code, auth)
        signed = raw.with_script(0, auth)
        return spend_shares(signed, lease, selected)

    def spend_shares(raw, lease, selected):
        signed = raw
        tail = b"".join(i.outpoint() for i in raw.inputs[1:])
        for i, (source, n) in enumerate(selected, 1):
            assert raw.inputs[i].outpoint() == tx.Input(source.txid_wire(), n).outpoint()
            output = source.outputs[n]
            image = tx.preimage_forkid(raw, i, output.value, output.script, 65)
            witness = script.push(tail)+script.push(lease.serialize())+script.push(image)
            verify_input(raw, output, output.script, witness, i)
            signed = signed.with_script(i, witness)
        return signed

    signed = spend(raw, parent, shares)
    relation = verify_lineage(signed, rows, policies, path, batch=True)
    assert signed.outputs[0] == parent.outputs[0]
    assert signed.outputs[1] == tx.Output(sum(t.outputs[n].value for t,n in shares), payments.p2pkh_lock(buyer[2]))
    assert relation["endpoint_credits"] == 105000
    from check_claim_continuation import check_named_batch
    check_named_batch(rows[7], parent, signed, policy)
    if export_inputs:
        return rows, signed, second
    if abi_only:
        return rows, signed, policy, relation
    print(statement(relation).decode(), signed.txid(), len(signed.serialize()))
    def refused(label, operation, error=vm.ScriptError):
        try:
            operation()
        except error as exc:
            print(label, type(exc).__name__, str(exc)[:80])
            return
        raise AssertionError(label)

    wrong = compile_profile(load_deploy(BASE/"cases.named-five-v10.json"), terminal=b"moneygod.",
                            batch=True, share_target=b"moneygod.")
    mixed = (shares[0], (deposit(wrong.locked_share), 0))
    refused("wrong terminal", lambda: spend(build(policy, parent, mixed), parent, mixed))
    short = replace(raw, outputs=(raw.outputs[0], replace(raw.outputs[1], value=199)))
    refused("underpayment", lambda: spend(short, parent, shares))
    refused("share underpayment", lambda: spend_shares(short, parent, shares))
    refused("transfer hiding shares", lambda: spend(raw, parent, shares, 1, sponsor_only=True))
    refused("ordinary transfer", lambda: spend(raw, parent, shares, 1))
    refused("ordinary renewal", lambda: spend(raw, parent, shares, 2))
    refused("extra change", lambda: spend(replace(raw, outputs=(*raw.outputs, tx.Output(1,b"\x51"))),
                                           parent, shares))
    refused("duplicate", lambda: build(policy, parent, (shares[0], shares[0])), ValueError)
    copy = replace(parent, inputs=(replace(parent.inputs[0], txid=b"X"*32), parent.inputs[1]))
    copied = spend(build(policy, copy, shares), copy, shares)
    print("copied lock passes local Scripts, no native lineage verifier")
    refused("wrong endpoint", lambda: verify_lineage(copied, rows, policies, path, batch=True), ValueError)
    refused("disconnected", lambda: verify_lineage(copied, [*rows[:-1], copy], policies, path, batch=True),
            ValueError)


if __name__ == "__main__":
    check()
