REQUIRE polynomial.fth

256 constant mldsa-degree
8380417 constant mldsa-q
136 constant mldsa-shake256-rate
221 constant mldsa-sample-bytes

( FIPS 204 Tables 1 and 2. Each record stores k, l, challenge bytes,
  tau, gamma1, z digit bits, gamma1 minus beta, gamma2, omega,
  high-part modulus, and w1 digit bits. )
create mldsa-44
    4 , 4 , 32 , 39 , 131072 , 18 , 130994 , 95232 , 80 , 44 , 6 ,
create mldsa-65
    6 , 5 , 48 , 49 , 524288 , 20 , 524092 , 261888 , 55 , 16 , 4 ,
create mldsa-87
    8 , 7 , 64 , 60 , 524288 , 20 , 524168 , 261888 , 75 , 16 , 4 ,

( Scratch storage for up to seven response polynomials and eight rows.
  Polynomials use signed 64-bit cells. The hint map and transcripts use bytes. )
create mldsa-response 14336 allot
create mldsa-challenge 2048 allot
create mldsa-row 2048 allot
create mldsa-hints 2048 allot
create mldsa-sample 221 allot
create mldsa-mu 64 allot
create mldsa-domain 2 allot
create mldsa-encoded-high 1024 allot
create mldsa-expected 64 allot

: mldsa-rows ( profile -- count ) @ ;
: mldsa-columns ( profile -- count ) cell+ @ ;
: mldsa-challenge-size ( profile -- size ) 2 cells + @ ;
: mldsa-challenge-weight ( profile -- weight ) 3 cells + @ ;
: mldsa-gamma1 ( profile -- value ) 4 cells + @ ;
: mldsa-response-bits ( profile -- bits ) 5 cells + @ ;
: mldsa-norm-limit ( profile -- value ) 6 cells + @ ;
: mldsa-gamma2 ( profile -- value ) 7 cells + @ ;
: mldsa-hint-limit ( profile -- weight ) 8 cells + @ ;
: mldsa-high-modulus ( profile -- value ) 9 cells + @ ;
: mldsa-high-bits ( profile -- bits ) 10 cells + @ ;

: mldsa-profile ( key-bytes -- profile ) { key-bytes -- }
    key-bytes 1312 = if mldsa-44 exit then
    key-bytes 1952 = if mldsa-65 exit then
    key-bytes 2592 = if mldsa-87 exit then
    0 ;

: mldsa-input-span? ( addr length -- valid ) { addr length -- }
    addr input-base < addr memory-size > or if 0 exit then
    length 0 < if 0 exit then
    length memory-size addr - <= ;

: mldsa-decode-hints ( source profile -- valid )
    { source profile | limit row start endpoint cursor previous digit -- }
    mldsa-hints 2048 erase
    profile mldsa-hint-limit to limit
    0 to row
    0 to start
    begin row profile mldsa-rows < while
        source limit + row + c@ to endpoint
        endpoint start < endpoint limit > or if 0 exit then
        -1 to previous
        start to cursor
        begin cursor endpoint < while
            source cursor + c@ to digit
            digit previous <= if 0 exit then
            1 mldsa-hints row mldsa-degree * + digit + c!
            digit to previous
            cursor 1+ to cursor
        repeat
        endpoint to start
        row 1+ to row
    repeat
    begin start limit < while
        source start + c@ if 0 exit then
        start 1+ to start
    repeat
    -1 ;

: mldsa-decode-response ( source profile -- valid )
    { source profile | count bits gamma limit index coefficient -- }
    profile mldsa-columns mldsa-degree * to count
    profile mldsa-response-bits to bits
    profile mldsa-gamma1 to gamma
    profile mldsa-norm-limit to limit
    0 to index
    begin index count < while
        gamma source index bits unpack-digit - to coefficient
        coefficient limit >= coefficient 0 limit - <= or if 0 exit then
        coefficient mldsa-response index cells + !
        index 1+ to index
    repeat
    profile mldsa-columns 0 ?do
        mldsa-response i mldsa-degree * cells + ntt
    loop
    -1 ;

: mldsa-sample-challenge ( source profile -- valid )
    { source profile | draw index sign-index candidate -- }
    mldsa-shake256-rate shake-begin
    source profile mldsa-challenge-size shake-absorb
    shake-finish
    mldsa-sample mldsa-sample-bytes shake-squeeze
    mldsa-challenge mldsa-degree cells erase
    8 to draw
    mldsa-degree profile mldsa-challenge-weight - to index
    0 to sign-index
    begin index mldsa-degree < while
        begin
            draw mldsa-sample-bytes >= if 0 exit then
            mldsa-sample draw + c@ to candidate
            draw 1+ to draw
            candidate index <=
        until
        mldsa-challenge candidate cells + @ mldsa-challenge index cells + !
        1 mldsa-sample sign-index 3 rshift + c@ sign-index 7 and rshift 1 and 2 * -
        mldsa-challenge candidate cells + !
        index 1+ to index
        sign-index 1+ to sign-index
    repeat
    mldsa-challenge ntt
    -1 ;

: mldsa-hash-message ( key key-bytes message message-bytes context context-bytes -- )
    { key key-bytes message message-bytes context context-bytes -- }
    mldsa-shake256-rate shake-begin
    key key-bytes shake-absorb
    shake-finish
    mldsa-mu 64 shake-squeeze
    0 mldsa-domain c!
    context-bytes mldsa-domain 1+ c!
    mldsa-shake256-rate shake-begin
    mldsa-mu 64 shake-absorb
    mldsa-domain 2 shake-absorb
    context context-bytes shake-absorb
    message message-bytes shake-absorb
    shake-finish
    mldsa-mu 64 shake-squeeze ;

: mldsa-use-hint ( coefficient hint gamma2 high-modulus -- digit )
    { coefficient hint gamma2 high-modulus | divisor low high -- }
    gamma2 2 * to divisor
    coefficient divisor mod to low
    low gamma2 > if low divisor - to low then
    coefficient low - mldsa-q 1- = if
        0 to high
        low 1- to low
    else
        coefficient low - divisor / to high
    then
    hint if
        low 0 > if high 1+ to high else high 1- to high then
        high 0 < if high high-modulus + to high then
        high high-modulus >= if high high-modulus - to high then
    then
    high ;

: mldsa-encode-row ( row-index profile destination -- )
    { row-index profile destination | hints gamma2 high-modulus bits accumulator used -- }
    mldsa-hints row-index mldsa-degree * + to hints
    profile mldsa-gamma2 to gamma2
    profile mldsa-high-modulus to high-modulus
    profile mldsa-high-bits to bits
    0 to accumulator
    0 to used
    mldsa-degree 0 ?do
        mldsa-row i cells + @ hints i + c@ gamma2 high-modulus mldsa-use-hint
        used lshift accumulator or to accumulator
        used bits + to used
        used 8 >= if
            accumulator 255 and destination c!
            destination 1+ to destination
            accumulator 8 rshift to accumulator
            used 8 - to used
        then
    loop ;

: mldsa-check-challenge ( key signature profile -- valid )
    { key signature profile | columns row-bytes row-count size difference -- }
    profile mldsa-columns to columns
    profile mldsa-rows to row-count
    profile mldsa-high-bits mldsa-degree * 8 / to row-bytes
    row-count 0 ?do
        key mldsa-response mldsa-challenge i columns mldsa-row verify-row
        i profile mldsa-encoded-high i row-bytes * + mldsa-encode-row
    loop
    profile mldsa-challenge-size to size
    mldsa-shake256-rate shake-begin
    mldsa-mu 64 shake-absorb
    mldsa-encoded-high row-count row-bytes * shake-absorb
    shake-finish
    mldsa-expected size shake-squeeze
    0 to difference
    size 0 ?do
        difference mldsa-expected i + c@ signature i + c@ xor or to difference
    loop
    difference 0= ;

: ml-dsa-verify ( public-key public-key-bytes message message-bytes signature signature-bytes context context-bytes -- valid )
    { public-key public-key-bytes message message-bytes signature signature-bytes context context-bytes
      | profile challenge-size response-size -- }
    public-key-bytes mldsa-profile to profile
    profile 0= if 0 exit then
    context-bytes 255 > if 0 exit then
    profile mldsa-challenge-size to challenge-size
    profile mldsa-columns mldsa-degree * profile mldsa-response-bits * 8 / to response-size
    challenge-size response-size + profile mldsa-hint-limit + profile mldsa-rows +
    signature-bytes <> if 0 exit then
    public-key public-key-bytes mldsa-input-span? 0= if 0 exit then
    message message-bytes mldsa-input-span? 0= if 0 exit then
    signature signature-bytes mldsa-input-span? 0= if 0 exit then
    context context-bytes mldsa-input-span? 0= if 0 exit then
    signature challenge-size + response-size + profile mldsa-decode-hints 0= if 0 exit then
    signature challenge-size + profile mldsa-decode-response 0= if 0 exit then
    signature profile mldsa-sample-challenge 0= if 0 exit then
    public-key public-key-bytes message message-bytes context context-bytes mldsa-hash-message
    public-key signature profile mldsa-check-challenge ;

export ml-dsa-verify
