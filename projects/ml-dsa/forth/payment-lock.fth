REQUIRE payment-binding.fth
REQUIRE challenge.fth

( The witness stack contains preimage, ML-DSA signature, and companion selector. )
: ml-dsa-payment-lock-for-layout ( script bytes bytes cell cell -- script )
    { code operands prefix profile polynomial -- }
    code ml-dsa-check-authorization
    op-swap op-hash256 op-dup op-rot
    operands prefix 32 profile polynomial ml-dsa-challenge-for-layout op-equalverify
    ml-dsa-bind-input ;

: ml-dsa-payment-lock ( script bytes bytes cell -- script )
    0 ml-dsa-payment-lock-for-layout ;

: ml-dsa-payment-44 ( -- script )
    bsv-empty bytes-empty bytes-empty 44 ml-dsa-payment-lock ;

: ml-dsa-payment-65 ( -- script )
    bsv-empty bytes-empty bytes-empty 65 ml-dsa-payment-lock ;

: ml-dsa-payment-87 ( -- script )
    bsv-empty bytes-empty bytes-empty 87 ml-dsa-payment-lock ;

: ml-dsa-polynomial-payment-44 ( -- script )
    bsv-empty bytes-empty bytes-empty 44 -1 ml-dsa-payment-lock-for-layout ;

: ml-dsa-polynomial-payment-65 ( -- script )
    bsv-empty bytes-empty bytes-empty 65 -1 ml-dsa-payment-lock-for-layout ;

: ml-dsa-polynomial-payment-87 ( -- script )
    bsv-empty bytes-empty bytes-empty 87 -1 ml-dsa-payment-lock-for-layout ;
