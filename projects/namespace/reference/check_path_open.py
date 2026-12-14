"""Exercise the actual v9 public control and terminal outpoints with synthetic funding."""
import json
import subprocess
import sys

from namespace_project._fixture import _key
from namespace_project.direct_fixed_delivery import prepare_settle
from namespace_project.direct_fixed_lease import lease_state, prepare_lease
from offline_buyout import fixture_spend
from offline_path_cli import PROJECT, compile_profile, load_deploy, tx
from offline_path_terminal import sponsor, witnessed, FEES
from offline_transfer import prepare


def cli(*args, data=b"", error=None):
    proc = subprocess.run([sys.executable, PROJECT / "reference/offline_registration.py", *args],
                          input=data, capture_output=True, timeout=90)
    if error:
        assert proc.returncode and error in proc.stderr.decode(), proc.stderr
        return
    assert proc.returncode == 0, proc.stderr
    if args[0] == "path-open":
        return proc.stdout, json.loads(proc.stderr.splitlines()[-1])
    return proc.stdout


def parse(line):
    return tx.Transaction.parse(bytes.fromhex(line.decode()))


def append(data, transaction):
    return data + transaction.serialize().hex().encode() + b"\n"


def query(name, data):
    return json.loads(cli("path-query", "--v9", name, data=data))


def open_name(name, data, key, zone, error=None):
    return cli("path-open", name, "--bidder", key[2].hex(), "--zone", zone,
               "--quote", "6400", "--gate", "114", data=data, error=error)


def main():
    policy = compile_profile(load_deploy(PROJECT / "contract/direct-fixed/cases.raises-five-v9.json"))
    zone = json.loads((PROJECT / "docs/offline-raises-five-v9.json").read_bytes())["initial_zone"]
    owner, recipient, other = _key(1), _key(2), _key(3)
    root = cli("path-init", "--v9")
    open_name("money", root, owner, zone, "canonical")
    open_name("mone.", root, owner, zone, "canonical")
    open_name("money.", cli("path-init"), owner, zone, "pinned root")
    initial, result = open_name("money.", root, owner, zone)
    assert [step["action"] for step in result["plan"]] == ["EXPAND"]*5 + ["OPEN"]
    y, opened = map(parse, initial.splitlines()[-2:])
    assert opened.inputs[0].outpoint() == tx.Input(y.txid_wire(), 0).outpoint()
    control = [y.txid(), 2]
    assert query("money", initial)["outpoint"] == control
    same, prior = open_name("money.", initial, other, zone)
    assert same == initial and not prior["plan"] and prior["role"] == "opened"

    # No intervening BID. Verify both pair inputs at the fixture's absolute gate.
    settlement = prepare_settle(policy, opened.serialize(), sponsor(opened, 0).serialize(), 0, **FEES)
    lease = witnessed(policy, opened, settlement)
    registered = append(initial, lease)
    old = lease_state(policy, lease.outputs[0])
    assert old.owner == owner[2] and old.zone.hex() == zone
    prepared = prepare(prepare_lease, policy, lease, sponsor(lease, policy.transfer_occupancy), 0,
                       owner[1], recipient[2], 5000)
    moved = fixture_spend(policy, lease, prepared.transaction, owner, prepared._intent[:-33])
    transferred = append(registered, moved)
    terminal = query("money.", transferred)
    assert terminal["role"] == "lease" and terminal["owner"] == recipient[2].hex()
    assert terminal["zone"] == zone and terminal["origin"] == old.round_id.hex()
    assert query("money", transferred)["outpoint"] == control
    same, prior = open_name("money.", transferred, other, zone)
    assert same == transferred and not prior["plan"] and prior["role"] == "lease"

    before, _ = open_name("moneygod.", registered, other, "33"*32)
    after, extension = open_name("moneygod.", transferred, other, "33"*32)
    assert before[len(registered):] == after[len(transferred):]
    assert extension["deepest"] == "money"
    assert [s["action"] for s in extension["plan"]] == ["EXPAND"]*3 + ["OPEN"]
    branch = list(map(parse, after[len(transferred):].splitlines()))
    assert len(branch) == 4
    parent = y
    for step, child in zip(extension["plan"][:3], branch[:3], strict=True):
        assert child.inputs[0].outpoint() == tx.Input(parent.txid_wire(), 2).outpoint()
        assert step["spent_control"] == [parent.txid(), 2]
        assert step["parent_successor"] == [child.txid(), 1]
        parent = child
    assert branch[-1].inputs[0].outpoint() == tx.Input(parent.txid_wire(), 0).outpoint()
    assert all(i.txid not in (lease.txid_wire(), moved.txid_wire()) for t in branch for i in t.inputs)
    assert query("money", after)["outpoint"] == [branch[0].txid(), 1]
    assert query("money.", after) == terminal
    assert query("moneygod.", after)["role"] == "opened"
    # Intermediate terminal already allocated. Only OPEN should be needed.
    reused, plan = open_name("moneygo.", after, other, "33"*32)
    assert [step["action"] for step in plan["plan"]] == ["OPEN"]
    assert parse(reused.splitlines()[-1]).inputs[0].outpoint() == tx.Input(branch[1].txid_wire(), 0).outpoint()
    cli("path-query", "--v9", "money.", data=append(after, opened), error="terminal outpoint already consumed")
    print(json.dumps(dict(initial=result, original_lease=lease.txid(), transferred=terminal,
                          extension=extension, unchanged_branch_bytes=True, existing_free=plan,
                          root_replacement_rejected=True, duplicate_open_rejected=True), indent=2))


if __name__ == "__main__":
    main()
