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

: reveal-native-key ( script -- script )
    reveal-native-xy op-2 op-mod op-2 op-add op-1 op-num2bin op-swap
    33 bsv-num op-num2bin 32 bsv-num op-split op-drop poker-reverse op-cat ;

: reveal-native-negate-key ( script -- script )
    op-1 op-split op-swap bytes-hex 01 bsv-push op-xor op-swap op-cat ;

: reveal-native-der-integer ( script -- script )
    op-0 op-swap bsv-empty poker-reverse-step 33 script-append-repeated op-drop
    op-size op-1 op-num2bin bytes-hex 02 bsv-push op-swap op-cat op-swap op-cat ;

: reveal-native-der ( script -- script )
    ( Native ECDSA r and s with mandatory ALL|FORKID and low S. )
    op-dup op-0notequal op-verify op-dup secp256k1-order op-swap op-sub op-min
    reveal-native-der-integer op-swap reveal-native-der-integer op-swap op-cat
    op-size op-1 op-num2bin bytes-hex 30 bsv-push op-swap op-cat op-swap op-cat
    bytes-hex 41 bsv-push op-cat ;

: reveal-native-fixed-der ( script -- script )
    secp256k1-gx op-swap reveal-native-der ;

: reveal-native-generator ( script -- script )
    ( b and Q. Check Q=bG with the same known nonce against Q and -Q. )
    op-over op-0 op-numequal op-if
        reveal-native-infinity op-equalverify op-drop
    op-else
        reveal-native-key op-toaltstack
        secp256k1-gx op-mul reveal-native-order
        op-dup reveal-native-hash op-add reveal-native-order reveal-native-fixed-der
        op-fromaltstack op-dup op-toaltstack op-checksigverify
        reveal-native-hash op-swap op-sub reveal-native-order reveal-native-fixed-der
        op-fromaltstack reveal-native-negate-key op-checksigverify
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
    reveal-native-der op-over at 256 + 64 reveal-part reveal-native-key op-checksigverify ;

: reveal-native-multiply ( script -- script )
    ( Validate the whole R = kP + aG relation. Offset points are distinct. )
    op-size 896 bsv-num op-numequalverify
    op-dup 128 reveal-native-scalar op-0 op-numequal op-if
        op-dup 160 reveal-native-scalar op-swap 64 64 reveal-part reveal-native-generator
    op-else
        op-dup 192 32 reveal-part op-over 544 32 reveal-part op-equal op-not op-verify
        192 reveal-native-witness-equation 544 reveal-native-witness-equation op-drop
    op-endif ;

: reveal-native-preimage ( script -- script )
    ( Keep the BIP143 digest modulo n, with 0 rejected for exact generator checks. )
    op-dup poker-preimage-check
    op-hash256 poker-reverse poker-unsigned reveal-native-order op-dup op-0notequal op-verify ;

bsv-effect: reveal-native-multiply-lock -- script ;
: reveal-native-multiply-lock
    ( Preimage and one multiplication packet. Arithmetic test entry. )
    bsv-empty op-depth op-2 op-numequalverify
    op-toaltstack secp256k1-field op-swap
    op-codeseparator reveal-native-preimage op-fromaltstack reveal-native-multiply op-2drop op-1 ;

( Experimental standalone DLEQ verifier. This entry is not a funds covenant. )
: reveal-native-fixed-base ( script bytes bytes -- script ) { code x y }
    code op-dup 0 reveal-native-field x bsv-num-be op-numequalverify
    op-dup 32 reveal-native-field y bsv-num-be op-numequalverify ;

: reveal-native-response ( script -- script )
    op-dup 128 reveal-native-scalar op-2 op-pick 99 reveal-native-scalar op-numequalverify ;

: reveal-native-challenge ( script -- script )
    op-dup 128 reveal-native-scalar op-2 op-pick
    reveal-context reveal-key reveal-c1 reveal-challenge op-nip op-numequalverify ;

: reveal-native-no-adjustment ( script -- script )
    op-dup 160 reveal-native-scalar op-0 op-numequalverify ;

: reveal-native-first ( script -- script )
    reveal-key-x reveal-key-y reveal-native-fixed-base
    op-dup 64 64 reveal-part
    op-2 op-pick 33 32 reveal-part op-3 op-pick 163 32 reveal-part op-cat op-equalverify
    reveal-native-challenge
    op-dup 160 reveal-native-scalar op-2 op-pick 99 reveal-native-scalar op-numequalverify
    reveal-native-multiply ;

: reveal-native-second-left ( script -- script )
    reveal-c1-x reveal-c1-y reveal-native-fixed-base
    reveal-native-response reveal-native-no-adjustment
    op-dup 64 64 reveal-part op-toaltstack reveal-native-multiply ;

: reveal-native-second-right ( script -- script )
    op-dup 0 64 reveal-part
    op-2 op-pick 0 32 reveal-part op-3 op-pick 131 32 reveal-part op-cat op-equalverify
    reveal-native-challenge reveal-native-no-adjustment
    op-dup 64 64 reveal-part op-toaltstack reveal-native-multiply ;

bsv-effect: reveal-native-dleq-lock -- script ;
: reveal-native-dleq-lock
    bsv-empty op-depth op-5 op-numequalverify
    op-toaltstack op-toaltstack op-toaltstack
    op-toaltstack secp256k1-field op-swap
    op-codeseparator reveal-native-preimage op-fromaltstack
    op-size 227 bsv-num op-numequalverify
    op-dup 0 33 reveal-part op-over 131 32 reveal-part reveal-decode op-2drop
    op-dup 33 33 reveal-part op-over 163 32 reveal-part reveal-decode op-2drop
    op-dup 66 33 reveal-part op-over 195 32 reveal-part reveal-decode op-2drop
    op-fromaltstack reveal-native-first
    op-fromaltstack reveal-native-second-left
    op-fromaltstack op-fromaltstack op-swap op-toaltstack reveal-native-second-right
    op-fromaltstack op-fromaltstack
    op-2 op-pick 66 32 reveal-part op-3 op-pick 195 32 reveal-part op-cat
    reveal-native-sum op-2drop op-drop op-1 ;
