REQUIRE signature.fth
REQUIRE sample-in-ball.fth
REQUIRE ntt-bsv.fth
REQUIRE polynomial-bsv.fth
REQUIRE use-hint.fth
REQUIRE shake-bsv.fth

( FIPS 204 parameters in order: k, l, challenge bytes, first sample index,
  response bits, hint weight, encoded high digit bits. )
: ml-dsa-bsv-profile ( cell -- bytes )
    dup 44 = if drop bytes-hex 040420d9125006 else
    dup 65 = if drop bytes-hex 060530cf143704 else
        87 = if bytes-hex 080740c4144b04 else bytes-empty then
    then then ;

: ml-dsa-sample-challenge-with-bank ( script bytes cell -- script ) { code parameters bank-depth -- }
    code parameters 2 bytes-index 221 bank-depth ml-dsa-shake256-packed-bank
    parameters 3 bytes-index ml-dsa-sample-stream ;

: ml-dsa-sample-challenge ( script bytes -- script )
    -1 ml-dsa-sample-challenge-with-bank ;

: ml-dsa-equation-for-layout ( script bytes bytes cell -- script )
    { code operands parameters layout -- }
    code operands parameters 0 bytes-index parameters 1 bytes-index
    parameters 4 bytes-index dup 1- 1 swap lshift
    layout 2 = if
        ml-dsa-verify-polynomial-t1-equation
    else
        layout if ml-dsa-verify-polynomial-equation else ml-dsa-verify-equation then
    then ;

: ml-dsa-reconstruct-equation ( script bytes bytes -- script )
    0 ml-dsa-equation-for-layout ;

: ml-dsa-use-hints ( script bytes -- script ) { code parameters -- }
    code parameters 0 bytes-index parameters 5 bytes-index ml-dsa-apply-hints ;

: ml-dsa-prefix-size ( bytes -- cell )
    OP_SIZE nip dup 0= if drop 66 then ;

: ml-dsa-hash-mu-with-bank ( script bytes cell cell -- script )
    { code prefix message-size bank-depth | prefix-size -- }
    ( Use the packed layout for the empty-context, 32-byte payment message. )
    prefix ml-dsa-prefix-size to prefix-size
    code prefix-size message-size + 64
    prefix-size 66 = message-size 32 = and if
        bank-depth ml-dsa-shake256-packed-bank
    else
        ml-dsa-shake256
    then ;

: ml-dsa-hash-mu ( script bytes cell -- script )
    -1 ml-dsa-hash-mu-with-bank ;

: ml-dsa-hash-challenge-with-bank ( script bytes cell -- script ) { code parameters bank-depth -- }
    ( The long w1 hash reuses the packed Keccak masks across its blocks. )
    code parameters 0 bytes-index parameters 6 bytes-index * 32 * 64 +
    parameters 2 bytes-index bank-depth ml-dsa-shake256-packed-bank ;

: ml-dsa-hash-challenge ( script bytes -- script )
    -1 ml-dsa-hash-challenge-with-bank ;

( Equation operands use the selected layout. The prefix is tr || context encoding.
  Empty values emit link slots for a key-independent empty-context payment.
  The t1 layout also receives the raw t1 bytes above the signature. )
: ml-dsa-reconstruct-challenge-for-layout ( script bytes bytes cell cell cell -- script )
    { code operands prefix message-size profile layout | parameters:bytes -- }
    profile ml-dsa-bsv-profile to parameters
    code layout 2 = if op-toaltstack then
    op-over op-size message-size bsv-num op-numequalverify op-drop

    ( Keep one mask bank below both inputs through all three hashes. )
    op-toaltstack shake-packed-mask-bank op-fromaltstack
    profile ml-dsa-decode-signature

    ( message, c_tilde, z, hints -> message, c_tilde, c || z )
    ( With hints on altstack, message, c_tilde and z remain below the copy being hashed. )
    op-toaltstack op-over parameters 3 ml-dsa-sample-challenge-with-bank
    op-swap op-cat
    layout 2 = if
        ( Take t1 from beneath hints, and keep hints available for UseHint. )
        op-fromaltstack op-fromaltstack op-swap op-toaltstack
    then
    operands parameters layout ml-dsa-equation-for-layout
    op-fromaltstack parameters ml-dsa-use-hints

    ( Hash the approval message, then recompute the signature challenge. )
    op-toaltstack op-toaltstack
    prefix OP_SIZE nip 0= if op-reserved else prefix bsv-push then
    op-swap op-cat prefix message-size 0 ml-dsa-hash-mu-with-bank
    op-fromaltstack op-swap op-fromaltstack op-cat
    ( The original c_tilde is the sole item above the bank and below the hash input. )
    parameters 1 ml-dsa-hash-challenge-with-bank
    op-toaltstack shake-packed-drop-masks op-fromaltstack ;

: ml-dsa-reconstruct-challenge ( script bytes bytes cell cell -- script )
    0 ml-dsa-reconstruct-challenge-for-layout ;

: ml-dsa-challenge-for-layout ( script bytes bytes cell cell cell -- script )
    { code operands prefix message-size profile layout -- }
    code bsv-empty operands prefix message-size profile layout ml-dsa-reconstruct-challenge-for-layout
    bsv-compact-stack bsv-cat-code ;

: ml-dsa-challenge ( script bytes bytes cell cell -- script )
    0 ml-dsa-challenge-for-layout ;

: ml-dsa-verify-message ( script bytes bytes cell cell -- script )
    ml-dsa-challenge op-equal ;

: ml-dsa-verify-message-t1 ( script bytes bytes bytes cell cell -- script )
    { code operands t1 prefix message-size profile -- }
    t1 OP_SIZE nip profile ml-dsa-bsv-profile 0 bytes-index polynomial-bsv-t1-size * = OP_VERIFY
    code t1 bsv-push operands prefix message-size profile 2 ml-dsa-challenge-for-layout op-equal ;
