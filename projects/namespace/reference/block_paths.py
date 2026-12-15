"""Ordered wire siblings. Adapt fourthgraph.compiler.merkle's index/node/path
loop to a bounded runtime depth and Bitcoin's untagged HASH256."""
from fourthgraph.bsv.script import asm as a, number as n, push
from fourthgraph.compiler.merkle import MAX_MERKLE_DEPTH
from fourthgraph.bsv.transaction import hash256

def root_code():
    # node path position -> root. No unconsumed index bits or partial siblings.
    step = (a('OP_SIZE OP_IF') + n(32) +
            a('OP_SPLIT OP_TOALTSTACK OP_ROT OP_DUP OP_2 OP_MOD '
              'OP_SWAP OP_2 OP_DIV OP_TOALTSTACK OP_IF OP_SWAP OP_ENDIF '
              'OP_CAT OP_HASH256 OP_FROMALTSTACK OP_SWAP OP_FROMALTSTACK OP_ENDIF'))
    return (a('OP_DUP OP_0 OP_GREATERTHANOREQUAL OP_VERIFY OP_ROT OP_SIZE') +
            n(32) + a('OP_NUMEQUALVERIFY OP_ROT OP_SIZE OP_0 OP_GREATERTHAN OP_VERIFY') +
            step * MAX_MERKLE_DEPTH +
            a('OP_SIZE OP_0 OP_NUMEQUALVERIFY OP_DROP OP_SWAP OP_0 OP_NUMEQUALVERIFY'))

def pair_code(field):
    # paths C B index sig header funding payload image state cb
    # Same block => equal physical depths, including odd duplicated nodes.
    return (n(9)+a('OP_PICK OP_SIZE OP_NIP')+n(9)+a('OP_PICK OP_SIZE OP_NIP OP_NUMEQUALVERIFY '
            'OP_HASH256 OP_9 OP_ROLL OP_0')+root_code()+
            a('OP_5 OP_PICK')+field(36,32)+a('OP_EQUALVERIFY '
            'OP_OVER')+field(68,32)+a('OP_8 OP_ROLL OP_8 OP_ROLL '
            'OP_DUP OP_0 OP_GREATERTHAN OP_VERIFY')+root_code()+
            a('OP_5 OP_PICK')+field(36,32)+a('OP_EQUALVERIFY'))

def branch(leaves, index):
    assert 0 <= index < len(leaves)
    path = bytearray()
    while len(leaves)>1:
        leaves = leaves + leaves[-1:]*(len(leaves)%2)
        path += leaves[index^1]
        leaves = [hash256(x+y) for x,y in zip(leaves[::2],leaves[1::2])]
        index >>= 1
    return leaves[0],bytes(path)

def height_code():
    # cb -> cb T. One null prevout, one-byte script length, canonical
    # direct push for BIP34 heights 128..499999996. Ignore miner suffix.
    return (a('OP_DUP OP_4 OP_SPLIT OP_NIP') + n(37) +
            a('OP_SPLIT OP_SWAP') + push(b'\x01'+bytes(32)+b'\xff'*4) +
            a('OP_EQUALVERIFY OP_1 OP_SPLIT OP_SWAP OP_BIN2NUM OP_DUP OP_3') +
            n(101) + a('OP_WITHIN OP_VERIFY OP_SPLIT OP_DROP '
                       'OP_1 OP_SPLIT OP_SWAP OP_BIN2NUM OP_DUP OP_2 OP_5 OP_WITHIN '
                       'OP_VERIFY OP_SPLIT OP_DROP OP_DUP OP_BIN2NUM OP_TUCK '
                       'OP_EQUALVERIFY OP_DUP') + n(128) + n(499999997) +
            a('OP_WITHIN OP_VERIFY'))
