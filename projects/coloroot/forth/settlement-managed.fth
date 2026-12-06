REQUIRE settlement-common.fth

( CR04 state is 136 immutable bytes, 33 holder bytes and one status byte.
  The immutable part includes the batch txid and manager key. Every spend
  includes one ordinary sponsor and ends at an approved verifier outpoint. )

: managed-batch-txid ( bytes -- bytes ) 71 skip 32 take ;
: managed-manager ( bytes -- bytes ) 103 skip 33 take ;
: managed-asset ( bytes -- bytes ) 136 take ;
: managed-holder ( bytes -- bytes ) 136 skip 33 take ;
: managed-status ( bytes -- bytes ) 169 skip 1 take ;

: managed-batch-point ( bytes bytes -- )
    OVER 32 take OP_EQUALVERIFY
    32 skip unsigned-le 6 < verify ;

( A TxOut has an eight-byte amount, CompactSize and a pushed state at byte 13. )
: managed-size ( bytes -- cell ) length 184 + ;
: managed-header ( bytes -- bytes )
    length 173 + le16 bytes-hex fd SWAP bytes-cat bytes-hex 4caa bytes-cat ;
: managed-output-holder ( bytes -- bytes ) 149 skip 33 take ;
: managed-output-status ( bytes -- bytes ) 182 skip 1 take ;

: managed-record ( bytes bytes bytes -- bytes )
    token-fields managed-header SWAP 8 skip 5 take OP_EQUALVERIFY
    tag-fields 13 skip 136 take OP_EQUALVERIFY
    DUP 183 skip code-fields bytes-hex ab SWAP bytes-cat OP_EQUALVERIFY
    DUP managed-output-holder 1 take DUP bytes-hex 02 OP_EQUAL
    IF DROP ELSE bytes-hex 03 OP_EQUALVERIFY THEN ;

: active-amount ( bytes bytes bytes -- cell )
    managed-record DUP managed-output-status bytes-hex 00 OP_EQUALVERIFY cr-amount ;

: first-active-amount ( bytes bytes bytes -- cell )
    amount-arguments managed-size take NIP token-arguments active-amount ;

: second-active-amount ( bytes bytes bytes -- cell )
    amount-arguments managed-size skip NIP second-arguments
    managed-size take token-arguments active-amount ;

lock: settle ( points:bytes other:bytes sponsor:bytes ordered:bytes action:bytes signature:bytes
               preimage:bytes state:bytes )
    preimage 4 take bytes-hex 02000000 OP_EQUALVERIFY
    preimage DUP length 8 - skip bytes-hex 0000000041000000 OP_EQUALVERIFY
    points length 108 = IF bytes-hex ffffffffffffffffffffffff
    ELSE bytes-hex ffffffffffffffffffffffffffffffff THEN
    OP_HASH256 preimage 36 skip 32 take OP_EQUALVERIFY

    state 170 bytes-check-size 3 take bytes-hex 435204 OP_EQUALVERIFY
    signature DUP length 1 - skip bytes-hex 41 OP_EQUALVERIFY
    points input-vector
    points OP_HASH256 preimage 4 skip 32 take OP_EQUALVERIFY
    points proof-point state managed-batch-txid managed-batch-point
    ordered OP_HASH256 preimage output-hash OP_EQUALVERIFY

    action bytes-hex 00 OP_EQUAL IF
        state managed-status bytes-hex 00 OP_EQUALVERIFY
        signature state managed-holder OP_CHECKSIGVERIFY

        points length 108 = IF
            preimage own-point points first-point OP_EQUALVERIFY
            other length 0= verify
            preimage own-amount
        ELSE
            preimage own-point points first-point OP_EQUAL
            IF 1 ELSE preimage own-point points second-point OP_EQUAL THEN verify
            preimage own-amount
            other points preimage own-point other-point opened-output
            preimage tx-code state managed-asset active-amount +
        THEN

        ordered length preimage tx-code managed-size 35 + < IF
            ordered preimage tx-code managed-size skip
            sponsor points sponsor-point sponsor-output check-change
            ordered preimage tx-code state managed-asset first-active-amount
        ELSE
            points length 108 = verify
            ordered preimage tx-code managed-size 2 * skip
            sponsor points sponsor-point sponsor-output check-change
            ordered preimage tx-code state managed-asset first-active-amount
            ordered preimage tx-code state managed-asset second-active-amount +
        THEN
        = verify
    ELSE
        points 108 bytes-check-size DROP
        preimage own-point points first-point OP_EQUALVERIFY
        other length 0= verify
        signature state managed-manager OP_CHECKSIGVERIFY

        ordered preimage tx-code managed-size skip
        sponsor points sponsor-point sponsor-output check-change
        ordered preimage tx-code managed-size take
        preimage tx-code state managed-asset managed-record
        DUP managed-output-holder state managed-holder OP_EQUALVERIFY

        action bytes-hex 01 OP_EQUAL IF
            state managed-status bytes-hex 00 OP_EQUALVERIFY
            DUP managed-output-status bytes-hex 01 OP_EQUALVERIFY
        ELSE
            action bytes-hex 02 OP_EQUALVERIFY
            state managed-status bytes-hex 01 OP_EQUALVERIFY
            DUP managed-output-status bytes-hex 00 OP_EQUALVERIFY
        THEN
        cr-amount preimage own-amount = verify
    THEN
    preimage bind-forkid-all verify ;
