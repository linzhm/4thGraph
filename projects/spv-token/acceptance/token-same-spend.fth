REQUIRE stdlib/wallet/pels-binding.fth
REQUIRE stdlib/wallet/pels-successor.fth

bytes-param: policy-packet 32 ;
bytes-param: output-hash 32 ;
bytes-param: previous-amount 8 ;
bytes-param: holder-key 33 ;
bytes-param: binding-key 33 ;

: same-spend-reverse-limb ( script -- script )
    bsv-empty op-1 op-split 15 script-append-repeated
    bsv-empty op-swap op-cat 15 script-append-repeated
;

: same-spend-public-packet ( script -- script )
    ( Runtime: view digest -- four ordered LE128 limbs. )
    16 bsv-num op-split op-swap same-spend-reverse-limb
    op-swap same-spend-reverse-limb op-cat
    policy-packet bsv-push op-swap op-cat
;

: same-spend-lock ( -- script )
    ( Runtime: holder signature, ForkID ALL preimage, Groth16 proof and auxiliaries. )
    bsv-empty op-depth op-3 op-numequalverify op-swap
    op-size 227 bsv-num op-numequalverify pels-assert-one-input
    op-dup op-size 52 bsv-num op-sub op-split op-nip pels-assert-all
    op-dup op-8 op-split op-drop previous-amount bsv-push op-equalverify
    12 bsv-num op-split op-nip 32 bsv-num op-split op-drop output-hash bsv-push op-equalverify
    op-hash256 op-rot
    op-dup op-size op-1sub op-split op-nip bytes-hex 41 bsv-push op-equalverify op-toaltstack
    op-dup pels-binding-der bytes-hex 41 bsv-push op-cat op-toaltstack
    same-spend-public-packet bsv-groth16-verify op-verify
    ( Both native checks execute against only this compact suffix. )
    op-fromaltstack op-fromaltstack op-codeseparator
    holder-key bsv-push op-checksigverify binding-key bsv-push op-checksig
;
