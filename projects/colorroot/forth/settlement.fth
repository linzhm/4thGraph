REQUIRE BSV

( Demo profile: token inputs, ordinary P2PKH sponsor, zero-sat proof vin.
  Token outputs come first. The only other output is optional sponsor change.
  The token amount is its TxOut.value. There is no separate units field. )

: take ( bytes cell -- bytes ) OP_SPLIT DROP ;
: skip ( bytes cell -- bytes ) OP_SPLIT NIP ;
: length ( bytes -- cell ) OP_SIZE NIP ;
: satoshis ( bytes -- cell ) 8 take unsigned-le ;
: cr-amount ( bytes -- cell ) satoshis DUP 0 > verify DUP 10001 < verify ;

( Preimage is version, hashPrevouts, hashSequence, outpoint, scriptCode,
  amount, sequence, hashOutputs, locktime, sighash type. )
: tx-code ( bytes -- bytes ) 107 skip DUP length 52 - take ;
: own-amount ( bytes -- cell ) DUP length 52 - skip cr-amount ;
: own-point ( bytes -- bytes ) 68 skip 36 take ;
: output-hash ( bytes -- bytes ) DUP length 40 - skip 32 take ;

( Immutable bytes: tag, issuer outpoint, rule digest and proof lock-field
  hash. The holder public key follows. PUSHDATA1 with 136 state bytes. )
: asset ( bytes -- bytes ) 103 take ;
: proof-field-hash ( bytes -- bytes ) 71 skip 32 take ;
: owner ( bytes -- bytes ) 103 skip 33 take ;
: token-size ( bytes -- cell ) length 150 + ;
: token-header ( bytes -- bytes )
    length 139 + le16 bytes-hex fd SWAP bytes-cat bytes-hex 4c88 bytes-cat ;

layout: token-fields ( record:bytes body:bytes identity:bytes -- identity body record record body )
layout: tag-fields ( identity:bytes body:bytes record:bytes -- body record identity record )
layout: code-fields ( body:bytes record:bytes suffix:bytes -- record suffix body )

: token-amount ( bytes bytes bytes -- cell )
    token-fields token-header SWAP 8 skip 5 take OP_EQUALVERIFY
    tag-fields 13 skip 103 take OP_EQUALVERIFY
    DUP 149 skip code-fields bytes-hex ab SWAP bytes-cat OP_EQUALVERIFY
    DUP 116 skip 1 take DUP bytes-hex 02 OP_EQUAL
    IF DROP ELSE bytes-hex 03 OP_EQUALVERIFY THEN
    cr-amount ;

( Open a resolved parent directly. Demo funding and settlements are version
  2 and have at most four inputs, and we open output indexes 0 through 3.
  CompactSize handles the full large verifier script and parent witnesses. )
: compact-size ( bytes -- bytes cell )
    1 OP_SPLIT SWAP unsigned-le
    DUP 253 < IF
    ELSE
        DUP 253 = IF DROP 2 OP_SPLIT SWAP unsigned-le DUP 252 > verify
        ELSE 254 = verify 4 OP_SPLIT SWAP unsigned-le DUP 65535 > verify THEN
    THEN ;

: skip-input ( bytes -- bytes ) 36 skip compact-size 4 + skip ;
: parent-outputs ( bytes -- bytes )
    DUP 4 take bytes-hex 02000000 OP_EQUALVERIFY
    4 skip compact-size DUP 0 > verify DUP 5 < verify
    SWAP skip-input SWAP
    DUP 1 > IF SWAP skip-input SWAP THEN
    DUP 2 > IF SWAP skip-input SWAP THEN
    3 > IF skip-input THEN ;

: output-size ( bytes -- cell )
    8 skip DUP length SWAP compact-size SWAP length ROT SWAP - + 8 + ;
: skip-output ( bytes -- bytes ) DUP output-size skip ;

layout: parent-opening ( raw:bytes point:bytes -- point raw raw point )
: opened-output ( bytes bytes -- bytes )
    parent-opening 32 take SWAP OP_HASH256 OP_EQUALVERIFY
    parent-outputs compact-size ROT 32 skip unsigned-le
    DUP 4 < verify 2DUP SWAP < verify NIP
    DUP 0 > IF SWAP skip-output SWAP THEN
    DUP 1 > IF SWAP skip-output SWAP THEN
    2 > IF skip-output THEN
    DUP output-size take ;

: first-point ( bytes -- bytes ) 36 take ;
: second-point ( bytes -- bytes ) 36 skip 36 take ;
: sponsor-point ( bytes -- bytes ) DUP length 72 - skip 36 take ;
: proof-point ( bytes -- bytes ) DUP length 36 - skip ;
: other-point ( bytes bytes -- bytes )
    OVER first-point OP_EQUAL IF second-point ELSE first-point THEN ;

layout: pairs-three ( a:bytes b:bytes c:bytes -- a b a c b c )
layout: pairs-four ( a:bytes b:bytes c:bytes d:bytes -- a b a c a d b c b d c d )
: different ( bytes bytes -- ) OP_EQUAL 0= verify ;
: input-vector ( bytes -- )
    DUP length 108 = IF
        36 OP_SPLIT 36 OP_SPLIT pairs-three different different different
    ELSE
        144 bytes-check-size 36 OP_SPLIT 36 OP_SPLIT 36 OP_SPLIT pairs-four
        different different different different different different
    THEN ;

: proof-commitment ( bytes bytes -- bytes )
    opened-output DUP 8 take bytes-hex 0000000000000000 OP_EQUALVERIFY
    8 skip OP_SHA256 ;

: sponsor-output ( bytes bytes -- bytes )
    opened-output 34 bytes-check-size
    DUP satoshis 0 > verify
    DUP 8 skip 4 take bytes-hex 1976a914 OP_EQUALVERIFY
    DUP 32 skip bytes-hex 88ac OP_EQUALVERIFY ;

: check-change ( bytes bytes -- )
    OVER length 0= IF 2DROP
    ELSE
        2DUP 8 skip SWAP 34 bytes-check-size 8 skip OP_EQUALVERIFY
        satoshis SWAP satoshis DUP 0 > verify SWAP < verify
    THEN ;

layout: amount-arguments ( outputs:bytes body:bytes identity:bytes --
                           identity body outputs outputs body )
layout: token-arguments ( identity:bytes body:bytes record:bytes -- record body identity )
layout: second-arguments ( identity:bytes body:bytes outputs:bytes -- identity body outputs body )
: first-amount ( bytes bytes bytes -- cell )
    amount-arguments token-size take NIP token-arguments token-amount ;
: second-amount ( bytes bytes bytes -- cell )
    amount-arguments token-size skip NIP second-arguments
    token-size take token-arguments token-amount ;

lock: settle ( points:bytes other:bytes sponsor:bytes proof:bytes ordered:bytes signature:bytes
               preimage:bytes state:bytes )
    preimage 4 take bytes-hex 02000000 OP_EQUALVERIFY
    preimage DUP length 8 - skip bytes-hex 0000000041000000 OP_EQUALVERIFY
    points length 108 = IF bytes-hex ffffffffffffffffffffffff
    ELSE bytes-hex ffffffffffffffffffffffffffffffff THEN
    OP_HASH256 preimage 36 skip 32 take OP_EQUALVERIFY

    state 136 bytes-check-size 3 take bytes-hex 435202 OP_EQUALVERIFY
    signature DUP length 1 - skip bytes-hex 41 OP_EQUALVERIFY
    signature state owner OP_CHECKSIGVERIFY

    points input-vector
    points OP_HASH256 preimage 4 skip 32 take OP_EQUALVERIFY
    proof points proof-point proof-commitment state proof-field-hash OP_EQUALVERIFY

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
