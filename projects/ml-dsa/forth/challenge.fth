REQUIRE signature.fth
REQUIRE sample-in-ball.fth
REQUIRE ntt-bsv.fth
REQUIRE use-hint.fth
REQUIRE shake-bsv.fth

( FIPS 204 parameters in order: k, l, challenge bytes, first sample index,
  response bits, hint weight, encoded high digit bits. )
: ml-dsa-bsv-profile ( cell -- bytes )
    dup 44 = if drop bytes-hex 040420d9125006 else
    dup 65 = if drop bytes-hex 060530cf143704 else
        87 = if bytes-hex 080740c4144b04 else bytes-empty then
    then then ;

: ml-dsa-sample-challenge ( script bytes -- script ) { code parameters -- }
    code parameters 2 bytes-index 221 ml-dsa-shake256-packed
    parameters 3 bytes-index ml-dsa-sample-stream ;

: ml-dsa-reconstruct-equation ( script bytes bytes -- script ) { code pointwise parameters -- }
    code pointwise parameters 0 bytes-index parameters 1 bytes-index
    parameters 4 bytes-index dup 1- 1 swap lshift ml-dsa-verify-equation ;

: ml-dsa-use-hints ( script bytes -- script ) { code parameters -- }
    code parameters 0 bytes-index parameters 5 bytes-index ml-dsa-apply-hints ;

: ml-dsa-prefix-size ( bytes -- cell )
    OP_SIZE nip dup 0= if drop 66 then ;

: ml-dsa-hash-mu ( script bytes cell -- script ) { code prefix message-size | prefix-size -- }
    ( Use the packed layout for the empty-context, 32-byte payment message. )
    prefix ml-dsa-prefix-size to prefix-size
    code prefix-size message-size + 64
    prefix-size 66 = message-size 32 = and if
        ml-dsa-shake256-packed
    else
        ml-dsa-shake256
    then ;

: ml-dsa-hash-challenge ( script bytes -- script ) { code parameters -- }
    ( The long w1 hash reuses the packed Keccak masks across its blocks. )
    code parameters 0 bytes-index parameters 6 bytes-index * 32 * 64 +
    parameters 2 bytes-index ml-dsa-shake256-packed ;

( Pointwise operands are dense big-endian columns. The prefix is tr || context encoding.
  Empty values emit link slots for a key-independent empty-context payment. )
: ml-dsa-reconstruct-challenge ( script bytes bytes cell cell -- script )
    { code pointwise prefix message-size profile | parameters:bytes -- }
    profile ml-dsa-bsv-profile to parameters
    code op-over op-size message-size bsv-num op-numequalverify op-drop
    profile ml-dsa-decode-signature

    ( message, c_tilde, z, hints -> message, c_tilde, c || z )
    op-toaltstack op-over parameters ml-dsa-sample-challenge
    op-swap op-cat pointwise parameters ml-dsa-reconstruct-equation
    op-fromaltstack parameters ml-dsa-use-hints

    ( Hash the approval message, then recompute the signature challenge. )
    op-toaltstack op-toaltstack
    prefix OP_SIZE nip 0= if op-reserved else prefix bsv-push then
    op-swap op-cat prefix message-size ml-dsa-hash-mu
    op-fromaltstack op-swap op-fromaltstack op-cat
    parameters ml-dsa-hash-challenge ;

: ml-dsa-challenge ( script bytes bytes cell cell -- script )
    { code pointwise prefix message-size profile -- }
    code bsv-empty pointwise prefix message-size profile ml-dsa-reconstruct-challenge
    bsv-compact-stack bsv-cat-code ;

: ml-dsa-verify-message ( script bytes bytes cell cell -- script )
    ml-dsa-challenge op-equal ;
