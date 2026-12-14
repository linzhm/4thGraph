"""Use only the offline app CLI. No signer, chain, prover or wallet."""
import gzip
import json
from hashlib import new, sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from check_sale_transport import BUYER, SELLER
from namespace_project.path import tx


def owner(key):
    return new("ripemd160",sha256(bytes.fromhex(key)).digest()).hexdigest()


def cli(*args, code=0):
    completed = subprocess.run([sys.executable,Path(__file__).with_name("offline_registration.py"),
                                "app","--v11", *map(str,args)],capture_output=True,timeout=45)
    assert completed.returncode == code, completed.stderr
    if code==2:
        return completed.stderr.decode()
    result = json.loads(completed.stdout)
    assert result["deployment"]=="isolated-two-share-v11" and result["currentness"]=="unknown"
    assert not result["chain_verified"] and result["time_eligibility"]=="unknown"
    return result


def run(directory):
    file = directory/"history.hex"
    root = cli("root")
    file.write_text(root["history"]+"\n")
    history = ["--history",file]

    def step(action, name, *args):
        existing = file.read_text().splitlines()
        result = cli(action,name,*history,*args)
        assert result["root"]==root["root"] and result["status"]=="preview"
        rows = result["history"].splitlines()
        assert rows[:len(existing)]==existing and len(result["plan"])==len(rows)-len(existing)
        file.write_text(result["history"]+"\n")
        return tx.Transaction.parse(bytes.fromhex(rows[-1]))

    def lookup(name):
        result = cli("lookup", name, *history)
        assert result["root"]==root["root"]
        return result

    def offer(key, price, zone):
        return ["--quote",price,"--bidder",owner(key),"--zone",zone]

    free = step("expand","money")
    opened = step("open","money.",*offer(SELLER,6400,"11"*32))
    assert opened.inputs[0].outpoint()==tx.Input(free.txid_wire(),0).outpoint()
    assert lookup("money.")["gate"]==114
    assert "1/16" in cli("bid","money.",*history,*offer(BUYER,6799,"22"*32),code=2)
    raised = step("bid","money.",*offer(BUYER,6800,"22"*32))
    settled = step("settle","money.")
    for parent, child in ((opened,raised),(raised,settled)):
        assert [x.outpoint() for x in child.inputs[:2]]==[tx.Input(parent.txid_wire(),i).outpoint() for i in (0,1)]
    assert len(settled.outputs)==1 and settled.locktime==113
    lease = lookup("money.")
    assert lease["outpoint"]==[settled.txid(),0] and lease["zone"]=="22"*32
    assert lease["credits"]==52500 and lease["owner"]==owner(BUYER)
    assert cli("settle","money.",*history,code=3)["reason"]=="missing_current_pair"
    change = cli("zone","money.",*history,"--public-key",BUYER,"--zone","33"*32)
    template = tx.Transaction.parse(bytes.fromhex(change["unsigned_tx"]))
    assert template.inputs[0].outpoint()==tx.Input(settled.txid_wire(),0).outpoint()
    lock = settled.outputs[0].script
    assert template.outputs[0].script==lock[:55]+b"\x33"*32+lock[87:]
    assert not any(i.script for i in template.inputs)
    assert "owner public key" in cli("zone","money.",*history,"--public-key",SELLER,"--zone","33"*32,code=2)
    before = file.read_text()
    assert cli("open","moneygod.",*history,*offer(SELLER,6401,"44"*32),code=3)["status"]=="unavailable"
    child = step("open","moneygod.",*offer(SELLER,6400,"44"*32))
    additions = [tx.Transaction.parse(bytes.fromhex(s)) for s in file.read_text()[len(before):].splitlines()]
    assert len(additions)==4 and additions[0].inputs[0].outpoint()==tx.Input(free.txid_wire(),2).outpoint()
    assert all(i.txid != settled.txid_wire() for t in additions for i in t.inputs)
    assert lookup("money.")==lease and lookup("moneygod.")["gate"]==130
    shares = cli("shares","money.",*history)["shares"]
    assert shares=={child.txid()+":7":100}
    refused = cli("claim","money.",*history,"--select",next(iter(shares)),code=3)
    assert refused["reason"]=="native_verifier_unavailable" and "unsigned_tx" not in refused
    assert cli("list",code=3)["reason"]=="unsupported_v11_market_path"
    # Stale pair, foreign graph and modified root must all fail before a preview.
    file.write_text(before+settled.serialize().hex()+"\n")
    assert "disconnected" in cli("lookup","money.",*history,code=2)
    from dataclasses import replace
    outside = replace(tx.Transaction.parse(bytes.fromhex(root["history"])),locktime=1)
    file.write_text(outside.serialize().hex()+"\n")
    assert "wrong compiled v11 root" in cli("lookup","money.",*history,code=2)
    with gzip.open(Path(__file__).parent/"fixtures/claim-v10/history.hex.gz") as other:
        file.write_bytes(other.readline())
    assert "wrong compiled v11 root" in cli("lookup","money.",*history,code=2)
    print(root["root"], opened.txid(), raised.txid(), settled.txid(), shares)


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        run(Path(temp))
