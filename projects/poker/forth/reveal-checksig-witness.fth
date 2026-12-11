REQUIRE sha256-wasm.fth
REQUIRE reveal-wasm-curve.fth

\ Public statement: context[32], key[33], C1[33].
\ The original 131-byte proof contains T, A, B and z. Build its 227-byte witness here.
create reveal-key-point 64 allot
create reveal-cipher-point 64 allot
create reveal-token-point 64 allot
create reveal-first-point 64 allot
create reveal-second-point 64 allot
create reveal-challenge-value 32 allot
create reveal-response-value 32 allot
create reveal-digest-value 32 allot
create reveal-inverse 32 allot
create reveal-reciprocal 32 allot
create reveal-work-value 32 allot
create reveal-shift-bound $402da1722fc9baee , $4551231950b75fc4 , 1 , 0 ,
create reveal-product-a 64 allot
create reveal-product-b 64 allot
create reveal-sum-point 64 allot
create reveal-hash-input 100 allot
create reveal-hash-a 32 allot
create reveal-hash-b 32 allot
create reveal-hash-c 32 allot
create reveal-xmd-domain $442f656c6666697a , $000e31762f51454c ,

: reveal-point-equal? ( a b -- flag ) { a b -- }
    a b rw-equal? a 32 + b 32 + rw-equal? and ;

: reveal-hash-field ( tag length point -- ) { tag length point -- }
    reveal-hash-a reveal-hash-input 32 move
    length reveal-hash-input 32 + 8 sha-write-be
    tag reveal-hash-input 40 + !
    33 reveal-hash-input 40 + length + 8 sha-write-be
    point reveal-hash-input 48 + length + 33 move
    reveal-hash-input 81 length + reveal-hash-a poker-sha256 ;

: reveal-hash-challenge ( statement proof -- ) { statement proof | value -- }
    statement 32 reveal-hash-a poker-sha256
    $6b70 2 statement 32 + reveal-hash-field
    $6572616873 5 proof reveal-hash-field
    $3163 2 statement 65 + reveal-hash-field
    $675f74 3 proof 33 + reveal-hash-field
    $31635f74 4 proof 66 + reveal-hash-field
    reveal-hash-input 48 erase
    reveal-hash-a reveal-hash-input 48 + 32 move
    0 reveal-hash-input 80 + c! $30 reveal-hash-input 81 + c! 0 reveal-hash-input 82 + c!
    reveal-xmd-domain reveal-hash-input 83 + 15 move
    reveal-hash-input 98 reveal-hash-a poker-sha256
    reveal-hash-a reveal-hash-input 32 move 1 reveal-hash-input 32 + c!
    reveal-xmd-domain reveal-hash-input 33 + 15 move
    reveal-hash-input 48 reveal-hash-b poker-sha256
    32 0 do reveal-hash-a i + c@ reveal-hash-b i + c@ xor reveal-hash-input i + c! loop
    2 reveal-hash-input 32 + c!
    reveal-hash-input 48 reveal-hash-c poker-sha256
    reveal-hash-b reveal-hash-input 32 move
    reveal-hash-c reveal-hash-input 32 + 16 move
    reveal-challenge-value 32 erase
    48 0 do
        8 0 do reveal-challenge-value dup dup rw-scalar-add loop
        reveal-hash-input i + c@ to value reveal-work-value 32 erase
        value reveal-work-value c!
        reveal-challenge-value reveal-work-value reveal-challenge-value rw-scalar-add
    loop ;

: reveal-load-proof ( proof -- flag ) { proof -- }
    proof reveal-token-point rw-decode-arkworks 0= if 0 exit then
    proof 33 + reveal-first-point rw-decode-arkworks 0= if 0 exit then
    proof 66 + reveal-second-point rw-decode-arkworks 0= if 0 exit then
    proof 99 + dup rw-scalar-canonical? 0= if drop 0 exit then reveal-response-value 32 move
    -1 ;

: reveal-load-statement ( statement proof -- flag ) { statement proof -- }
    statement 32 + reveal-key-point rw-decode-arkworks 0= if 0 exit then
    statement 65 + reveal-cipher-point rw-decode-arkworks 0= if 0 exit then
    proof reveal-load-proof 0= if 0 exit then
    statement proof reveal-hash-challenge -1 ;

: reveal-first-relation? ( -- flag )
    reveal-response-value reveal-product-a rw-generator-mul
    reveal-challenge-value reveal-key-point reveal-product-b rw-point-mul
    reveal-product-a reveal-product-b reveal-sum-point rw-point-add
    reveal-sum-point reveal-first-point reveal-point-equal? ;

: reveal-second-products ( -- )
    reveal-response-value reveal-cipher-point reveal-product-a rw-point-mul
    reveal-challenge-value reveal-token-point reveal-product-b rw-point-mul ;

: reveal-proof-relation? ( statement proof -- flag )
    reveal-load-statement 0= if 0 exit then
    reveal-first-relation? 0= if 0 exit then
    reveal-second-products
    reveal-product-a reveal-product-b reveal-sum-point rw-point-add
    reveal-sum-point reveal-second-point reveal-point-equal? ;

: reveal-encode-proof ( proof output -- ) { proof output -- }
    proof output 131 move
    reveal-token-point 32 + output 131 + 32 move
    reveal-first-point 32 + output 163 + 32 move
    reveal-second-point 32 + output 195 + 32 move ;

: reveal-shift ( adjustment record d -- flag ) { adjustment record d | nonce-x b -- }
    record 32 erase d record !
    record record 32 + rw-generator-mul
    reveal-sum-point record 32 + record 96 + rw-point-add
    record 96 + to nonce-x
    nonce-x reveal-shift-bound rw-less? nonce-x rw-scalar-canonical? 0= or
    if 0 exit then
    record adjustment reveal-work-value rw-scalar-add
    reveal-work-value reveal-inverse reveal-work-value rw-scalar-mul
    nonce-x reveal-reciprocal rw-scalar-inv
    reveal-digest-value reveal-reciprocal reveal-reciprocal rw-scalar-mul
    record 160 + to b
    reveal-work-value reveal-reciprocal b rw-scalar-sub
    b record 192 + rw-generator-mul
    nonce-x reveal-inverse record 320 + rw-scalar-mul
    b rw-generator reveal-work-value rw-scalar-mul
    reveal-digest-value reveal-work-value reveal-reciprocal rw-scalar-add
    reveal-reciprocal rw-zero? if 0 exit then
    reveal-digest-value reveal-work-value reveal-reciprocal rw-scalar-sub
    reveal-reciprocal rw-zero? if 0 exit then -1 ;

: reveal-packet ( base result scalar adjustment out -- flag )
    { base result scalar adjustment out | next accepted -- }
    base out 64 move result out 64 + 64 move
    scalar out 128 + 32 move adjustment out 160 + 32 move
    out 192 + 704 erase
    scalar rw-zero? if -1 exit then
    scalar reveal-inverse rw-scalar-inv
    result reveal-sum-point 64 move
    0 to accepted out 192 + to next
    128 1 do
        adjustment next i reveal-shift if
            base next 192 + next 256 + rw-point-add
            next 256 + rw-point-infinity? 0= if
                accepted 1+ to accepted
                accepted 2 = if -1 exit then
                next 352 + to next
            then
        then
    loop 0 ;

: reveal-hash256 ( source size digest -- ) { source size digest -- }
    source size digest poker-sha256 digest 32 digest poker-sha256 ;

: reveal-load-digest ( source length -- flag )
    reveal-hash-a reveal-hash256
    reveal-hash-a reveal-digest-value rw-digest-scalar
    reveal-digest-value rw-zero? 0= ;

: reveal-build-packets ( output -- flag ) { output -- }
    reveal-key-point reveal-first-point reveal-challenge-value reveal-response-value output reveal-packet
    0= if 0 exit then
    reveal-cipher-point reveal-product-a reveal-response-value rw-zero output 896 + reveal-packet
    0= if 0 exit then
    reveal-token-point reveal-product-b reveal-challenge-value rw-zero output 1792 + reveal-packet ;

: reveal-packets ( statement proof preimage length output -- flag )
    { statement proof preimage length output -- }
    statement proof reveal-proof-relation? 0= if 0 exit then
    preimage length reveal-load-digest 0= if 0 exit then
    output reveal-build-packets ;
