"""Offline v11 derivative. Two-leaf block, coinbase at 0, actual BID at 1."""
import json, subprocess, tempfile, shutil, time
from pathlib import Path
from dataclasses import replace
from struct import pack
from unittest.mock import patch
from claim_lineage import BASE
from namespace_project import direct_fixed_source as src
from namespace_project.direct_fixed_bid import prepare_bid,tx,_encode_table
from namespace_project.direct_fixed_delivery import free_output,prepare_open,prepare_settle
from offline_path_terminal import sponsor,FEES
from fourthgraph.bsv.script import asm as a, push, number as n
from fourthgraph.bsv.chain_gang import validate_at_heights
from script import verify_message_script

HERE=Path(__file__).parent
def oracle(header,seed=47):
    with tempfile.TemporaryDirectory() as d:
        shutil.copy(HERE/'settle_header.capnp',d)
        js=(HERE/'settle_header.mjs').read_text()
        Path(d,'settle_header.mjs').write_text(js.replace('SEED',str(seed)).replace('HEADER',str(list(header))))
        log=subprocess.check_output([Path.home()/'node_modules/workerd/bin/workerd','test','settle_header.capnp'],cwd=d,stderr=subprocess.STDOUT)
        return {k:bytes.fromhex(v) for k,v in json.loads(next(x for x in log.splitlines() if x.startswith(b'{'))).items()}

CB=pack('<I',1)+b'\x01'+bytes(32)+b'\xff'*4+b'\x04\x02'
def field(offset,size):
    return n(offset)+a('OP_SPLIT OP_NIP')+n(size)+a('OP_SPLIT OP_DROP')

def guard(key, paths=False):
    # sig header coinbase funding payload ForkID state. Only the reserve role checks evidence.
    code=a('OP_DUP')+field(0,1)+push(b'\0')+a('OP_EQUAL OP_3 OP_PICK OP_SIZE OP_NIP OP_0 OP_NUMEQUAL OP_BOOLAND OP_IF')
    # stack includes condition during PICK: payload is three down.
    if paths:
        from block_paths import height_code, pair_code
        code+=a('OP_DEPTH OP_10 OP_NUMEQUALVERIFY OP_4 OP_ROLL')+height_code()+a('OP_3 OP_ADD')
    else:
        code+=a('OP_DEPTH')+n(7)+a('OP_NUMEQUALVERIFY OP_4 OP_ROLL OP_DUP')+n(43)+a('OP_SPLIT OP_SWAP')+push(CB)+a('OP_EQUALVERIFY')
        code+=a('OP_2 OP_SPLIT OP_DROP OP_BIN2NUM OP_DUP')+n(128)+a('OP_GREATERTHANOREQUAL OP_VERIFY OP_3 OP_ADD')
    # Compare max(T+3,D0-1) with the same image later authenticated by PELS.
    code+=a('OP_2 OP_PICK')+field(93,4)+a('OP_BIN2NUM OP_1SUB OP_MAX OP_3 OP_PICK OP_SIZE OP_8 OP_SUB OP_SPLIT OP_NIP OP_4 OP_SPLIT OP_DROP OP_BIN2NUM OP_NUMEQUALVERIFY')
    # One joint proof: H(H(coinbase) || image.outpoint.txid).
    if paths:
        code+=pair_code(field)
    else:
        code+=a('OP_HASH256 OP_2 OP_PICK')+field(68,32)+a('OP_CAT OP_HASH256 OP_5 OP_PICK')+field(36,32)+a('OP_EQUALVERIFY')
    code+=a('OP_TOALTSTACK ' * 4)+a('OP_SIZE')+n(80)+a('OP_NUMEQUALVERIFY')
    code+=push(b'HeadersOracle/v1/regtest\0')+a('OP_SWAP OP_CAT OP_SHA256 OP_SWAP')
    return code+verify_message_script(key,32,context=b'')+a('OP_VERIFY')+a('OP_FROMALTSTACK '*4)+a('OP_ENDIF')

def policy(key, paths=False, *, boundary=False, final_bid=False, inherit=False, prefix_pair=False):
    with tempfile.TemporaryDirectory() as d:
        root=Path(d)/'forth'
        shutil.copytree(src.SOURCE.parent,root)
        source=root/src.SOURCE.name
        f=source/'direct_fixed_delivery.fth'
        old='44 4 trailer-field exit-uint op-numequalverify'
        assert f.read_text().count(old)==1
        f.write_text(f.read_text().replace(old,'44 4 trailer-field exit-uint op-lessthanorequal op-verify'))
        if inherit:
            # Isolated role 05 only. Do not change role 06 or existing deployments.
            assert boundary
            market = root / "market-seven.fth"
            buyout = (root / "buyout-five-v5.fth").read_text().split(": buyout-only ",1)[1].split(";",1)[0]
            start = buyout.index("    op-over 85 4 take-field")
            end = buyout.index("    bytes-hex 0000000000000000", start)
            buyout = buyout[:start] + "    op-over 85 4 take-field op-cat\n" + buyout[end:]
            buyout = "\n".join(line for line in buyout.splitlines() if "buyout-occupancy" not in line)
            text = market.read_text()
            assert text.count("op-else buyout-only op-endif")==2
            word = ": inherited-sale " + buyout + "\n;\n"
            market.write_text(text.replace(": lease-market-v7 ",word+": lease-market-v7 ")
                              .replace("op-else buyout-only op-endif","op-else inherited-sale op-endif",1))
        if final_bid:
            # SIGHASH_ALL|FORKID commits to all three sequences at offset 36.
            assert boundary
            bid_source=source/'direct_auction.fth'
            marker='44 4 trailer-field bytes-hex 00000000 bsv-push op-equalverify'
            text=bid_source.read_text()
            assert text.count(marker)==1
            expected=tx.hash256(bytes.fromhex('ffffffff')*3).hex()
            check=f'36 32 preimage-field bytes-hex {expected} bsv-push op-equalverify'
            bid_source.write_text(text.replace(marker,marker+'\n    '+check))
        with patch.object(src,'SOURCE',source):
            profile=src.load_deploy(BASE/'cases.named-five-v10.json')
            if prefix_pair:
                assert inherit and boundary
                from check_prefix_pair import compile_pair
                p, prefixes = compile_pair(profile)
            else:
                p=src.compile_profile(profile,terminal=b'money.',batch=True)
    if boundary:
        from boundary_guard import boundary_guard
        p = replace(p,auction_code=boundary_guard(key,field)+p.auction_code,inherit_buyout=inherit)
        return (p, prefixes) if prefix_pair else p
    return replace(p,auction_code=guard(key,paths)+p.auction_code)

def validate(label,spend,parents,ok=True):
    start=time.monotonic()
    try:
        validate_at_heights(spend,parents,spend_height=max(1004,spend.locktime+1),activation_height=3,utxo_heights=(1000,1000,990) if len(spend.inputs)==3 else (990,)*len(spend.inputs))
    except ValueError as e:
        if ok or 'Error evaluating the script' not in str(e): raise
    else:
        assert ok,label
    print(label,ok,round(time.monotonic()-start,3))

def create(p,gate):
    free=tx.Transaction((tx.Input(b'F'*32,0),),(free_output(p),))
    leader=b'L'*20
    funds=sponsor(free,6400)
    prep=prepare_open(p,free.serialize(),0,funds.serialize(),0,bidder=leader,zone=b'Z'*32,opening_sats=6400,gate_height=gate,**FEES)
    opened=prep.transaction.with_script(0,prep.covenant_script_sigs[0])
    validate('OPEN',opened,(free,funds))
    funds=sponsor(opened,6800)
    prep=prepare_bid(p,opened.serialize(),funds.serialize(),0,_encode_table([(leader,6400)]),bidder=b'B'*20,zone=b'Y'*32,quote=6800,prefix_payees=p.prefix_payees,**FEES)
    bid=prep.transaction
    for i,w in enumerate(prep.covenant_script_sigs): bid=bid.with_script(i,w)
    validate('BID',bid,(opened,funds))
    return bid

def block(bid,t):
    cb=CB+pack('<H',t)+b'\x00'+b'\xff'*4+b'\x01'+bytes(8)+b'\x01\x51'+bytes(4)
    root=tx.hash256(tx.hash256(cb)+bid.txid_wire())
    return pack('<I',2)+b'P'*32+root+pack('<III',1700000000,0x207fffff,0),cb

def run(p,gate,t):
    bid=create(p,gate)
    head,cb=block(bid,t)
    proof=oracle(head)
    funds=sponsor(bid,0)
    due=max(gate,t+4)
    def case(label,ok=False,parent=bid,header=head,coinbase=cb,sig=proof['regtest'],lock=due-1,final=False):
        prepared=prepare_settle(p,parent.serialize(),funds.serialize(),0,**FEES)
        spend=replace(prepared.transaction,locktime=lock)
        if final: spend=replace(spend,inputs=tuple(replace(i,sequence=0xffffffff) for i in spend.inputs))
        for i in range(2):
            image=tx.preimage_forkid(spend,i,parent.outputs[i].value,p.auction_code,65)
            witness=(push(sig)+push(header)+push(coinbase) if i==0 else b'')
            witness+=push(spend.inputs[2].outpoint())+push(b'')+push(image)
            spend=spend.with_script(i,witness)
        validate(label,spend,(parent,funds),ok)
        return spend
    spend=case('SETTLE',True)
    print('txid',bid.txid(), 'lock',len(bid.outputs[0].script),'witness',[len(i.script) for i in spend.inputs],'bytes',len(spend.serialize()))
    case('early',lock=due-2)
    if gate>t+4:return
    case('all final',final=True)
    case('other market',sig=oracle(head,48)['regtest'])
    case('wrong network',sig=proof['testnet'])
    case('wrong header',header=head[:-1]+b'\x01')
    case('wrong coinbase',coinbase=cb[:-1]+b'\x01')
    other=replace(bid,locktime=1)
    case('other BID',parent=other)
    # Leave both original images, header and signature intact while spending a copy.
    forged=replace(spend,inputs=tuple(replace(x,txid=other.txid_wire()) if i<2 else x
                                      for i,x in enumerate(spend.inputs)))
    validate('stale authenticated images',forged,(other,funds),False)
    case('missing signature',sig=b'')
    case('wrong header length',header=head+b'X')
    print('joint evidence',sum(len(push(x)) for x in (proof['regtest'],head,cb)))
    for h in (t+1,t+2,t+3,t+4):
        eligible=spend.locktime<h or all(i.sequence==0xffffffff for i in spend.inputs)
        assert eligible==(h>=due)
        print('IsFinalTx model',h,eligible)

if __name__=='__main__':
    p=policy(oracle(bytes(80))['pk'])
    run(p,995,1000)
    run(p,1010,1000)
