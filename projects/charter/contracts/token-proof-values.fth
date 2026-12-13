REQUIRE stdlib/wallet/pels-binding.fth

bytes-param: policy-packet 32 ;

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
