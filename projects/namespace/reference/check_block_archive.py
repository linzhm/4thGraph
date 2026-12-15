"""WoC testnet inclusion only. Index 472 is not a Namespace BID."""
from check_settle_header import validate,tx,n,a,push
from block_paths import height_code,root_code,branch
import json
from pathlib import Path
d=json.loads(Path(__file__).with_name('fixtures').joinpath('header-1774737.json').read_text())
header=bytes.fromhex(d['header'])
assert tx.hash256(header)[::-1].hex()==d['block']
root,path=header[36:68],bytes.fromhex(d['path'])
cb=bytes.fromhex(d['coinbase'])
cp=b''.join(map(bytes.fromhex,d['siblings']))
lock=height_code()+n(1774737)+a('OP_NUMEQUALVERIFY OP_HASH256 OP_SWAP OP_0')+root_code()+push(root)+a('OP_EQUALVERIFY')+push(bytes.fromhex(d['last']))+a('OP_SWAP')+n(472)+root_code()+push(root)+a('OP_EQUAL')
parent=tx.Transaction((tx.Input(bytes(32),0),),(tx.Output(1000,lock),))
for x,y,ok in [(path,cp,True),(path[::-1],cp,False),(path,cp[::-1],False)]:
 spend=tx.Transaction((tx.Input(parent.txid_wire(),0,push(x)+push(y)+push(cb)),),(tx.Output(500,b'\x51'),))
 validate('archive 1774737 depth 9',spend,(parent,),ok)
