"""Offline app regression. No wallet, signing, broadcast or node."""
import gzip
import json
import subprocess
import sys
from tempfile import TemporaryDirectory
from pathlib import Path

from check_sale_transport import BUYER, SELLER, HERE, cli
from offline_sale_cli import read_tx, tx

FIX = HERE / "fixtures"


def app(*args, payload=b""):
    reply = json.loads(cli("app", *args, payload=payload))
    assert reply["currentness"] == "unknown" and not reply["chain_verified"]
    return reply


def main():
    lease, listing, funds = [FIX/f"market-v7-{kind}.hex" for kind in ("lease","listing","funding")]
    source = ["--lease",lease,"--listing",listing]
    terms = app("query", *source)
    assert terms["listing_authorization_verified"] and terms["status"]=="history_unverified"
    point = terms["listing"][0]+":0"
    packet = cli("pack","--market-v7",*source)
    imported = app("import-beef","--outpoint",point,payload=packet)
    assert imported["listing_tx"]==read_tx(listing).serialize().hex() and not imported["inclusion_verified"]
    pay = ["--public-key",BUYER,"--funding",funds,"--funding-vout",2,"--fee-sats",5000]
    buy = app("buyout","--outpoint",point,*pay,payload=packet)
    legacy = json.loads(cli("buyout","--market-v7",*source,*pay))
    assert buy["status"]=="preview" and buy["price_sats"]==terms["price_sats"]
    assert all(buy[k]==v for k,v in legacy.items())
    raw = tx.Transaction.parse(bytes.fromhex(buy["unsigned_tx"]))
    assert not any(i.script for i in raw.inputs) and raw.inputs[0].txid==read_tx(listing).txid_wire()
    cli("app","query",*source,"--route","stark",error="unrecognized arguments")
    cli("app","import-beef","--outpoint","00"*32+":0",payload=packet,error="outpoint mismatch")
    for action, index, args in [("list",0,["--lease",lease,"--price-sats",terms["price_sats"]]),
                                ("cancel",1,source)]:
        reply = app(action,*args,"--public-key",SELLER,"--funding",funds,"--funding-vout",index,"--fee-sats",5000)
        assert reply["status"]=="preview"
    print("signed LIST",point,"unsigned BUYOUT",buy["candidate_id"])
    report = json.loads((HERE.parent/"docs/offline-transfer-five-v8.json").read_bytes())["transfer"]
    move = app("transfer","--previous",FIX/"transfer-v8-delivery.hex","--funding",FIX/"transfer-v8-funding.hex",
               "--funding-vout",6,"--fee-sats",5000,"--public-key",BUYER,"--recipient-hash",report["recipient"])
    assert move["candidate_id"]==report["unsigned_id"]
    with TemporaryDirectory() as temp:
        path = Path(temp)/"path"
        path.write_text(app("root")["history"]+"\n")
        assert app("lookup","money.","--history",path)["status"]=="absent_in_history"
        from build_zone_state import build
        from bsv_zone_io import wasm_state
        from types import SimpleNamespace
        config = build(Path(temp)/"zone")
        adapter = SimpleNamespace(manifest=Path(config["file"]),manifest_sha256=config["sha256"])
        key = {"relative":"@", "kind":"A"}
        records = [{"key":key,"value":"192.0.2.42"}]
        root = wasm_state(adapter,"zone_root",records=records)["zone"]
        opening = Path(temp)/"opening.json"
        opening.write_text(json.dumps({k:wasm_state(adapter,"prove_zone_record",records=records,key=record)
                                       for k,record in [("record",key),("offline_guard",dict(key,kind="YNSOFFLINE"))]}))
        opened = app("open","money.","--history",path,"--bidder","11"*20,"--zone",root,
                     "--quote",6400,"--gate",114)
        assert [step["action"] for step in opened["plan"]] == ["EXPAND"]*5+["OPEN"]
        path.write_text(opened["history"]+"\n")
        assert app("prefix","money","--history",path)["outpoint"] == opened["plan"][-1]["preserved_control"]
        query = app("lookup","money.","--history",path)
        assert query["role"]=="opened" and query["quote_sats"]==6400
        previous = Path(temp)/"auction"
        previous.write_text(opened["history"].splitlines()[-1])
        from offline_path_terminal import sponsor
        for action, amount, extra in [("bid",6800,["--table",opened["table"],"--quote",6800,
                                                    "--bidder","33"*20,"--zone","44"*32]),("settle",0,[])]:
            fund = Path(temp)/"fee"
            fund.write_text(sponsor(read_tx(previous),amount).serialize().hex())
            prepared = app(action,"--previous",previous,"--funding",fund,"--funding-vout",0,"--fee-sats",5000,*extra)
            assert prepared["time_eligibility"]=="unknown" and len(prepared["covenant_script_sigs"])==2
            print(action,prepared["candidate_id"])
        settlement = tx.Transaction.parse(bytes.fromhex(prepared["unsigned_tx"]))
        for i,w in enumerate(prepared["covenant_script_sigs"]):
            settlement = settlement.with_script(i,bytes.fromhex(w))
        path.write_text(opened["history"]+"\n"+settlement.serialize().hex()+"\n")
        resolved = app("resolve","money.","--history",path,"--opening",opening)
        assert resolved["verified_zone_value"]=="192.0.2.42"
        print("resolved",resolved["verified_zone_value"],resolved["status"])
        old = FIX/"transfer-v8-delivery.hex"
        for op, price, extra in [("renew",2000,[]),("zone",0,["--zone","77"*32])]:
            fund.write_text(sponsor(read_tx(old),price).serialize().hex())
            response = app(op,"--previous",old,"--funding",fund,"--funding-vout",0,"--fee-sats",5000,
                           "--public-key",BUYER,*extra)
            assert response["credits"] == (157500 if op=="renew" else 105000)
        args = []
        for name, index in (("child",3),("deposit",0),("transfer",0)):
            source = Path(temp)/name
            source.write_bytes(gzip.decompress((FIX/f"claim-v11/{name}.hex.gz").read_bytes()).splitlines()[index])
            if name!="transfer":
                args.extend(["--source",source])
        shares = app("shares","money.",*args)["shares"]
        assert list(shares.values())==[100,100]
        for selected in shares:
            args.extend(["--select",selected])
        refusal = subprocess.run([sys.executable,HERE/"offline_registration.py","app","claim","money.",
                                  "--lease",source,*args],capture_output=True,timeout=30)
        assert refusal.returncode==3,refusal.stderr
        response = json.loads(refusal.stdout)
        assert response["reason"]=="native_verifier_unavailable" and "unsigned_tx" not in response
        print("transfer",move["candidate_id"],"selected shares",len(shares),"claim unavailable")


if __name__ == "__main__":
    main()
