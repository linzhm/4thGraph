REQUIRE settlement-common.fth

( Batch profile: token inputs, P2PKH fee sponsor, pre-approved zero-sat
  verifier output. Token outputs precede optional sponsor change.
  State bytes 71 through 102 hold the batch transaction ID in wire order. )

: batch-txid ( bytes -- bytes ) 71 skip 32 take ;
: check-batch-point ( bytes bytes -- )
    OVER 32 take OP_EQUALVERIFY
    32 skip unsigned-le 6 < verify ;

lock: settle ( points:bytes other:bytes sponsor:bytes ordered:bytes signature:bytes
               preimage:bytes state:bytes )
    preimage 4 take bytes-hex 02000000 OP_EQUALVERIFY
    preimage DUP length 8 - skip bytes-hex 0000000041000000 OP_EQUALVERIFY
    points length 108 = IF bytes-hex ffffffffffffffffffffffff
    ELSE bytes-hex ffffffffffffffffffffffffffffffff THEN
    OP_HASH256 preimage 36 skip 32 take OP_EQUALVERIFY

    state 136 bytes-check-size 3 take bytes-hex 435203 OP_EQUALVERIFY
    signature DUP length 1 - skip bytes-hex 41 OP_EQUALVERIFY
    signature state owner OP_CHECKSIGVERIFY

    points input-vector
    points OP_HASH256 preimage 4 skip 32 take OP_EQUALVERIFY
    points proof-point state batch-txid check-batch-point

    points length 108 = IF
        preimage own-point points first-point OP_EQUALVERIFY
        other length 0= verify
        preimage own-amount
    ELSE
        preimage own-point points first-point OP_EQUAL
        IF 1 ELSE preimage own-point points second-point OP_EQUAL THEN verify
        preimage own-amount
        other points preimage own-point other-point opened-output
        preimage tx-code state asset token-amount +
    THEN

    ordered OP_HASH256 preimage output-hash OP_EQUALVERIFY
    ordered length preimage tx-code token-size 35 + < IF
        ordered preimage tx-code token-size skip
        sponsor points sponsor-point sponsor-output check-change
        ordered preimage tx-code state asset first-amount
    ELSE
        points length 108 = verify
        ordered preimage tx-code token-size 2 * skip
        sponsor points sponsor-point sponsor-output check-change
        ordered preimage tx-code state asset first-amount
        ordered preimage tx-code state asset second-amount +
    THEN
    = verify
    preimage bind-forkid-all verify ;
