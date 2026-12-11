REQUIRE reveal-proof.fth
REQUIRE poker-spend.fth

: reveal-native-order ( script -- script )
    secp256k1-order op-mod op-dup op-0 op-lessthan op-if secp256k1-order op-add op-endif ;

: reveal-native-hash ( script -- script )
    ( The authenticated ECDSA digest is the second item from the bottom. )
    op-depth op-2 op-sub op-pick ;

: reveal-native-field ( script cell -- script ) { code at }
    code at 32 reveal-part script-le-unsigned ;

: reveal-native-scalar ( script cell -- script ) { code at }
    code at reveal-native-field op-dup secp256k1-order op-lessthan op-verify ;

: reveal-native-infinity ( script -- script )
    op-0 64 bsv-num op-num2bin ;

: reveal-native-xy ( script -- script )
    ( Canonical finite point, x and y in 32-byte unsigned LE fields. )
    32 bsv-num op-split script-le-unsigned op-swap script-le-unsigned op-swap
    op-dup secp256k1-field op-lessthan op-verify
    op-over secp256k1-field op-lessthan op-verify
    op-over op-dup op-mul op-2 op-pick op-mul op-7 op-add secp256k1-reduce
    op-over op-dup op-mul secp256k1-reduce op-numequalverify ;

: reveal-native-project ( script -- script )
    op-dup reveal-native-infinity op-equal op-if
        op-drop op-0 op-1 op-0
    op-else
        reveal-native-xy op-1
    op-endif ;

: reveal-native-sum ( script -- script )
    ( Two wire points and a claimed sum. Test projectively so infinity is defined. )
    op-toaltstack op-toaltstack reveal-native-project op-fromaltstack reveal-native-project
    secp256k1-add op-fromaltstack
    op-dup reveal-native-infinity op-equal op-if
        op-drop op-0 op-numequalverify op-2drop
    op-else
        reveal-native-xy reveal-equals
    op-endif ;

: reveal-native-reverse2 ( script -- script )
    op-1 op-split op-swap op-cat ;

: reveal-native-reverse4 ( script -- script )
    op-2 op-split reveal-native-reverse2 op-swap reveal-native-reverse2 op-cat ;

: reveal-native-reverse8 ( script -- script )
    op-4 op-split reveal-native-reverse4 op-swap reveal-native-reverse4 op-cat ;

: reveal-native-reverse16 ( script -- script )
    op-8 op-split reveal-native-reverse8 op-swap reveal-native-reverse8 op-cat ;

: reveal-native-reverse32 ( script -- script )
    16 bsv-num op-split reveal-native-reverse16 op-swap reveal-native-reverse16 op-cat ;

: reveal-native-key ( script -- script )
    reveal-native-xy op-2 op-mod op-2 op-add op-1 op-num2bin op-swap
    33 bsv-num op-num2bin 32 bsv-num op-split op-drop reveal-native-reverse32 op-cat ;

: reveal-native-negate-key ( script -- script )
    op-1 op-split op-swap bytes-hex 01 bsv-push op-xor op-swap op-cat ;

: reveal-native-der-integer ( script -- script )
    ( Reverse a positive Script number while keeping any DER sign padding. )
    op-size op-toaltstack 33 bsv-num op-num2bin
    32 bsv-num op-split op-swap reveal-native-reverse32 op-cat
    33 bsv-num op-fromaltstack op-sub op-split op-nip
    op-size op-1 op-num2bin bytes-hex 02 bsv-push op-swap op-cat op-swap op-cat ;

: reveal-native-der ( script -- script )
    ( Native ECDSA r and s with mandatory ALL|FORKID and low S. )
    op-dup op-0notequal op-verify op-dup secp256k1-order op-swap op-sub op-min
    reveal-native-der-integer op-swap reveal-native-der-integer op-swap op-cat
    op-size op-1 op-num2bin bytes-hex 30 bsv-push op-swap op-cat op-swap op-cat
    bytes-hex 41 bsv-push op-cat ;

: reveal-native-k1-x ( -- bytes )
    bytes-hex 79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798 ;

: reveal-native-k2-x ( -- bytes )
    bytes-hex c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5 ;

: reveal-native-k3-x ( -- bytes )
    bytes-hex f9308a019258c31049344f85f89d5229b531c845836f99b08601f113bce036f9 ;

: reveal-native-inv1 ( -- bytes )
    bytes-hex 01 ;

: reveal-native-inv2 ( -- bytes )
    bytes-hex 7fffffffffffffffffffffffffffffff5d576e7357a4501ddfe92f46681b20a1 ;

: reveal-native-inv3 ( -- bytes )
    bytes-hex aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa9d1c9e899ca306ad27fe1945de0242b81 ;

: reveal-native-queue ( script -- script )
    op-toaltstack op-toaltstack op-1 op-toaltstack ;

: reveal-native-dummy ( script -- script )
    op-0 op-toaltstack ;

: reveal-native-generator-sign ( script -- script )
    ( Keep key and coefficient. Switch nonce if the signature would have s=0. )
    op-dup secp256k1-gx op-mul reveal-native-hash op-add reveal-native-order
    op-dup op-if
        secp256k1-gx op-swap
    op-else
        op-drop op-dup reveal-native-k2-x bsv-num-be op-mul reveal-native-hash op-add
        reveal-native-inv2 bsv-num-be op-mul reveal-native-order
        reveal-native-k2-x bsv-num-be op-swap
    op-endif
    reveal-native-der op-2 op-pick reveal-native-queue ;

: reveal-native-generator ( script -- script )
    ( For nonzero h, checks against Q and -Q remove the x-only ambiguity. )
    ( If a signature selects nonce 2, its x is distinct from the negative of nonce 1's x. )
    op-over op-0 op-numequal op-if
        reveal-native-infinity op-equalverify op-drop
        reveal-native-dummy reveal-native-dummy
    op-else
        reveal-native-key op-swap reveal-native-generator-sign
        op-swap reveal-native-negate-key op-swap op-negate reveal-native-generator-sign op-2drop
    op-endif ;

: reveal-native-witness-equation ( script cell -- script ) { code at }
    ( Multiplication record. Verify a shifted x-coordinate, retaining the record. )
    ( Record header P,R,k,a; each 352-byte shift is d,U,W,b,V,J,s. )
    code op-dup at reveal-native-scalar op-over at 32 + 64 reveal-part reveal-native-generator
    op-dup 64 64 reveal-part op-over at 32 + 64 reveal-part
    op-2 op-pick at 96 + 64 reveal-part reveal-native-sum
    op-dup at 160 + reveal-native-scalar op-over at 192 + 64 reveal-part reveal-native-generator
    op-dup 0 64 reveal-part op-over at 192 + 64 reveal-part
    op-2 op-pick at 256 + 64 reveal-part reveal-native-sum

    ( r is an unambiguous x-coordinate, because p-n <= r < n. )
    op-dup at 96 + reveal-native-field
    op-dup secp256k1-field secp256k1-order op-sub secp256k1-order op-within op-verify
    op-over 128 reveal-native-scalar

    ( Check the generator adjustment and the ECDSA inverse factor. )
    op-2dup op-4 op-pick at 160 + reveal-native-scalar op-mul op-mul
    op-over reveal-native-hash op-mul op-add
    op-3 op-pick 160 reveal-native-scalar op-4 op-pick at reveal-native-scalar op-add
    op-3 op-pick op-mul op-sub reveal-native-order op-0 op-numequalverify
    op-2 op-pick at 320 + reveal-native-scalar op-tuck op-mul reveal-native-order
    op-2 op-pick op-numequalverify
    reveal-native-der op-over at 256 + 64 reveal-part reveal-native-key reveal-native-queue ;

: reveal-native-multiply ( script -- script )
    ( Distinct generator shifts cannot both satisfy the negated-point alternative. )
    op-size 896 bsv-num op-numequalverify
    op-dup 128 reveal-native-scalar op-0 op-numequal op-if
        op-dup 0 64 reveal-part reveal-native-project op-2drop op-drop
        op-dup 160 reveal-native-scalar op-swap 64 64 reveal-part reveal-native-generator
        8 0 do reveal-native-dummy loop
    op-else
        op-dup 192 32 reveal-part op-over 544 32 reveal-part op-equal op-not op-verify
        192 reveal-native-witness-equation 544 reveal-native-witness-equation op-drop
    op-endif ;

: reveal-native-digest ( script -- script )
    op-hash256 reveal-native-reverse32 script-le-unsigned reveal-native-order ;

: reveal-native-nonzero-digest ( script -- script )
    ( A zero residue cannot distinguish Q and -Q in generator checks. )
    reveal-native-digest op-dup op-0notequal op-verify ;

: reveal-native-auth-pair ( script bytes bytes -- script ) { code r inverse }
    ( Keep h and use G as the known public key. Each r identifies a unique x. )
    code op-dup r bsv-num-be op-add reveal-native-order op-dup op-if
        inverse bsv-num-be op-mul reveal-native-order r bsv-num-be op-swap
    op-else
        op-drop op-dup reveal-native-k3-x bsv-num-be op-add
        reveal-native-inv3 bsv-num-be op-mul reveal-native-order
        reveal-native-k3-x bsv-num-be op-swap
    op-endif
    reveal-native-der bytes-hex 0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798 bsv-push
    op-checksigverify ;

: reveal-native-auth-digest ( script -- script )
    ( Distinct r values eliminate the alternative h'= -h-2*r. )
    reveal-native-k1-x reveal-native-inv1 reveal-native-auth-pair
    reveal-native-k2-x reveal-native-inv2 reveal-native-auth-pair op-drop ;

( Experimental standalone DLEQ verifier. This entry is not a funds covenant. )
: reveal-native-fixed-base ( script bytes -- script ) { code encoding }
    ( Match the same finite point the transcript commits to. )
    code encoding bsv-push op-over 32 32 reveal-part reveal-decode op-drop
    op-over 0 reveal-native-field op-numequalverify ;

: reveal-native-response ( script cell -- script ) { code depth }
    code op-dup 128 reveal-native-scalar depth bsv-num op-pick 99 reveal-native-scalar op-numequalverify ;

: reveal-native-challenge ( script cell -- script ) { code depth }
    code op-dup 128 reveal-native-scalar depth bsv-num op-pick
    reveal-context reveal-key reveal-c1 reveal-challenge op-nip op-numequalverify ;

: reveal-native-no-adjustment ( script -- script )
    op-dup 160 reveal-native-scalar op-0 op-numequalverify ;

: reveal-native-first ( script -- script )
    reveal-key reveal-native-fixed-base
    op-dup 64 64 reveal-part
    op-4 op-pick 33 32 reveal-part 5 script-pick-depth 163 32 reveal-part op-cat op-equalverify
    4 reveal-native-challenge
    op-dup 160 reveal-native-scalar op-4 op-pick 99 reveal-native-scalar op-numequalverify
    reveal-native-multiply ;

: reveal-native-second-left ( script -- script )
    reveal-c1 reveal-native-fixed-base
    3 reveal-native-response reveal-native-no-adjustment
    op-dup 64 64 reveal-part op-swap reveal-native-multiply ;

: reveal-native-second-right ( script -- script )
    op-dup 0 64 reveal-part
    op-3 op-pick 0 32 reveal-part op-4 op-pick 131 32 reveal-part op-cat op-equalverify
    3 reveal-native-challenge reveal-native-no-adjustment
    op-dup 64 64 reveal-part op-swap reveal-native-multiply ;

: reveal-native-check-deferred ( script -- script )
    op-fromaltstack op-if op-fromaltstack op-fromaltstack op-checksigverify op-endif ;

bsv-effect: reveal-native-multiply-deferred-lock -- script ;
: reveal-native-multiply-deferred-lock
    bsv-empty op-depth op-2 op-numequalverify op-swap op-dup op-toaltstack
    reveal-native-nonzero-digest
    secp256k1-field op-swap op-2 op-roll reveal-native-multiply op-2drop
    op-codeseparator 10 0 do reveal-native-check-deferred loop
    op-fromaltstack reveal-native-digest reveal-native-auth-digest op-1 ;

bsv-effect: reveal-native-dleq-lock -- script ;
: reveal-native-dleq-lock
    bsv-empty op-depth op-5 op-numequalverify
    op-4 op-roll op-dup op-toaltstack
    reveal-native-nonzero-digest
    secp256k1-field op-swap
    4 0 do op-5 op-roll loop
    op-3 op-pick op-size 227 bsv-num op-numequalverify op-drop
    op-3 op-pick op-dup 0 33 reveal-part op-over 131 32 reveal-part reveal-decode op-2drop op-drop
    op-3 op-pick op-dup 33 33 reveal-part op-over 163 32 reveal-part reveal-decode op-2drop op-drop
    op-3 op-pick op-dup 66 33 reveal-part op-over 195 32 reveal-part reveal-decode op-2drop op-drop
    op-2 op-roll reveal-native-first
    op-swap reveal-native-second-left op-swap reveal-native-second-right
    op-2 op-pick 66 32 reveal-part op-3 op-pick 195 32 reveal-part op-cat
    reveal-native-sum op-2drop op-drop
    op-codeseparator
    30 0 do reveal-native-check-deferred loop
    op-fromaltstack reveal-native-digest reveal-native-auth-digest op-1 ;
