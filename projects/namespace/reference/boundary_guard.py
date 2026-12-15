"""New isolated lock. One signed endpoint W=max(D0-1,T+3)."""
from fourthgraph.bsv.script import asm as a, push, number as n
from block_paths import height_code, pair_code, root_code
from script import verify_message_script

MAX_LINKS=1008

def boundary_guard(key,field):
    # sig W wp wcb cp bp pos intermediate T funding payload image state
    code=(a('OP_DUP')+field(0,1)+push(b'\0')+
          a('OP_EQUAL OP_3 OP_PICK OP_SIZE OP_NIP OP_0 OP_NUMEQUAL OP_BOOLAND OP_IF '
            'OP_DEPTH OP_14 OP_NUMEQUALVERIFY OP_4 OP_ROLL'))
    # Keep T to check exact header count. Later PELS authenticates this same image.
    code+=height_code()+a('OP_DUP OP_TOALTSTACK OP_3 OP_ADD OP_2 OP_PICK')+field(93,4)
    code+=a('OP_BIN2NUM OP_1SUB OP_MAX OP_3 OP_PICK OP_SIZE OP_8 OP_SUB OP_SPLIT '
            'OP_NIP OP_4 OP_SPLIT OP_DROP OP_BIN2NUM OP_OVER OP_NUMEQUALVERIFY')
    # ... state cb W_height. Require exactly W-T-1 intermediate headers.
    code+=a('OP_DUP OP_FROMALTSTACK OP_SUB OP_1SUB')+n(80)+a('OP_MUL OP_8 OP_PICK '
            'OP_SIZE OP_NIP OP_NUMEQUALVERIFY OP_11 OP_PICK')
    code+=height_code()+a('OP_NIP OP_NUMEQUALVERIFY')
    code+=pair_code(field)+a('OP_TOALTSTACK '*4)
    # sig W wp wcb intermediate T. Each previous hash is in wire order.
    code+=a('OP_SIZE')+n(80)+a('OP_NUMEQUALVERIFY OP_HASH256 OP_SWAP')
    step=(a('OP_SIZE OP_IF')+n(80)+a('OP_SPLIT OP_TOALTSTACK OP_DUP')+
          field(4,32)+a('OP_ROT OP_EQUALVERIFY OP_HASH256 OP_FROMALTSTACK OP_ENDIF'))
    code+=step*(MAX_LINKS-1)
    code+=a('OP_SIZE OP_0 OP_NUMEQUALVERIFY OP_DROP OP_3 OP_PICK')+field(4,32)+a('OP_EQUALVERIFY')
    # W coinbase position zero, including single-transaction blocks.
    code+=a('OP_HASH256 OP_SWAP OP_SIZE OP_IF OP_0')+root_code()
    code+=a('OP_ELSE OP_DROP OP_ENDIF OP_OVER')+field(36,32)+a('OP_EQUALVERIFY')
    code+=a('OP_SIZE')+n(80)+a('OP_NUMEQUALVERIFY')+push(b'HeadersOracle/v1/regtest\0')
    code+=a('OP_SWAP OP_CAT OP_SHA256 OP_SWAP')+verify_message_script(key,32,context=b'')
    return code+a('OP_VERIFY')+a('OP_FROMALTSTACK '*4)+a('OP_ENDIF')
