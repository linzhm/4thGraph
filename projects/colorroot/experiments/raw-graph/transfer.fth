REQUIRE BSV

( The compiler supplies unsigned-le, le16, and the shared ForkID ALL binder. )
: take ( bytes cell -- bytes ) OP_SPLIT DROP ;
: skip ( bytes cell -- bytes ) OP_SPLIT NIP ;
: length ( bytes -- cell ) OP_SIZE NIP ;
: positive-units ( bytes -- cell )
    unsigned-le DUP 0 > verify DUP 10001 < verify ;
: token-size ( bytes -- cell ) length 87 + ;
: tx-code ( bytes -- bytes )
    107 skip DUP length 52 - take ;
: output-hash ( bytes -- bytes )
    DUP length 40 - skip 32 take ;
: output-hash-check ( bytes bytes -- )
    output-hash SWAP OP_HASH256 OP_EQUALVERIFY ;
: asset ( bytes -- bytes ) 39 take ;
: owner ( bytes -- bytes ) 41 skip 33 take ;
: units ( bytes -- cell ) 39 skip 2 take positive-units ;

( TxOut: 1000 sats, CompactSize, push of 74 state bytes, separator, code. )
: output-header ( bytes -- bytes )
    length 76 + le16
    bytes-hex e803000000000000fd SWAP bytes-cat
    bytes-hex 4a bytes-cat ;

layout: token-fields ( record:bytes body:bytes identity:bytes -- identity body record record body )

layout: tag-fields ( identity:bytes body:bytes record:bytes -- body record identity record )
layout: code-fields ( body:bytes record:bytes suffix:bytes -- record suffix body )

: token-units ( bytes bytes bytes -- cell )
    token-fields output-header SWAP 12 take OP_EQUALVERIFY
    tag-fields 12 skip 39 take OP_EQUALVERIFY
    DUP 86 skip code-fields bytes-hex ab SWAP bytes-cat OP_EQUALVERIFY
    12 skip units ;

: fee-output ( bytes -- )
    34 bytes-check-size 8 skip
    DUP 4 take bytes-hex 1976a914 OP_EQUALVERIFY
    24 skip bytes-hex 88ac OP_EQUALVERIFY ;

( Read the input vector before resolving the other token's actual vout.
  Profile v1 accepts one to three parent inputs, with script lengths < 65536. )
: skip-input ( bytes -- bytes )
    36 skip 1 OP_SPLIT SWAP unsigned-le
    DUP 253 =
    IF DROP 2 OP_SPLIT SWAP unsigned-le DUP 252 > verify
    ELSE DUP 253 < verify THEN
    4 + skip ;

: parent-outputs ( bytes -- bytes )
    DUP 4 take bytes-hex 02000000 OP_EQUALVERIFY
    4 skip 1 OP_SPLIT SWAP unsigned-le
    DUP 0 > verify DUP 4 < verify
    SWAP skip-input SWAP
    DUP 1 > IF SWAP skip-input SWAP THEN
    2 > IF skip-input THEN ;

layout: parent-opening ( raw:bytes point:bytes size:cell -- size point raw raw point )

layout: parent-slot ( size:cell point:bytes outputs:bytes count:cell -- size outputs count point )
layout: first-opening ( size:cell outputs:bytes -- size outputs size outputs )
: skip-first-token ( cell bytes -- cell bytes )
    first-opening 8 skip 3 take SWAP 11 - le16 bytes-hex fd SWAP bytes-cat OP_EQUALVERIFY
    OVER skip ;

: opened-token ( bytes bytes cell -- bytes )
    parent-opening 32 take SWAP OP_HASH256 OP_EQUALVERIFY
    parent-outputs 1 OP_SPLIT SWAP unsigned-le
    DUP 1 > verify DUP 4 < verify
    parent-slot 32 skip unsigned-le
    DUP 2 < verify 2DUP SWAP 1 - < verify
    NIP IF skip-first-token THEN SWAP take ;

layout: merge-fields ( state:bytes record:bytes body:bytes -- record body state state )
layout: merge-sum ( record:bytes body:bytes state:bytes amount:cell -- amount record body state )
: token-sum ( bytes bytes bytes -- cell )
    ( Current state, other TxOut, current code. )
    merge-fields units merge-sum
    ( Other TxOut and code are checked against this token's asset prefix. )
    asset token-units + ;

: first-point ( bytes -- bytes ) 36 take ;
: second-point ( bytes -- bytes ) 36 skip 36 take ;

: other-point ( bytes bytes -- bytes )
    OVER first-point OP_EQUAL IF second-point ELSE first-point THEN ;

layout: resolve-other ( raw:bytes point:bytes all:bytes body:bytes -- raw all point body )
layout: parent-arguments ( raw:bytes all:bytes point:bytes size:cell -- raw size all point )
: other-token ( bytes bytes bytes bytes -- bytes )
    resolve-other token-size parent-arguments
    other-point SWAP opened-token ;

layout: amount-arguments ( outputs:bytes body:bytes identity:bytes --
                           identity body outputs outputs body )
layout: token-arguments ( identity:bytes body:bytes record:bytes -- record body identity )
layout: second-arguments ( identity:bytes body:bytes outputs:bytes -- identity body outputs body )
: first-amount ( bytes bytes bytes -- cell )
    amount-arguments token-size take NIP token-arguments token-units ;
: second-amount ( bytes bytes bytes -- cell )
    amount-arguments token-size skip NIP second-arguments
    token-size take token-arguments token-units ;

lock: transfer ( points:bytes other:bytes ordered:bytes signature:bytes preimage:bytes state:bytes )
    preimage 4 take bytes-hex 02000000 OP_EQUALVERIFY
    preimage DUP length 4 - skip bytes-hex 41000000 OP_EQUALVERIFY
    preimage DUP length 8 - skip 4 take bytes-hex 00000000 OP_EQUALVERIFY

    state 74 bytes-check-size 3 take bytes-hex 435201 OP_EQUALVERIFY
    signature DUP length 1 - skip bytes-hex 41 OP_EQUALVERIFY
    signature state owner OP_CHECKSIGVERIFY

    points OP_HASH256 preimage 4 skip 32 take OP_EQUALVERIFY
    points length 72 =
    IF
        preimage 68 skip 36 take points first-point OP_EQUALVERIFY
        other length 0= verify
        state units
    ELSE
        points 108 bytes-check-size DROP
        points first-point points second-point OP_EQUAL 0= verify
        preimage 68 skip 36 take points first-point OP_EQUAL
        IF 1 ELSE preimage 68 skip 36 take points second-point OP_EQUAL THEN verify
        state other preimage 68 skip 36 take points preimage tx-code other-token
        preimage tx-code token-sum
    THEN

    ordered preimage output-hash-check
    ordered DUP length 34 - skip fee-output
    ordered length preimage tx-code token-size 34 + =
    IF
        ordered preimage tx-code state asset first-amount
    ELSE
        points length 72 = verify
        ordered length preimage tx-code token-size 2 * 34 + = verify
        ordered preimage tx-code state asset first-amount
        ordered preimage tx-code state asset second-amount +
    THEN
    = verify
    preimage bind-forkid-all verify ;
