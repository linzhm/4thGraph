REQUIRE payment-binding.fth
REQUIRE challenge.fth

( The witness stack contains preimage, ML-DSA signature, and companion selector. )
: ml-dsa-payment-lock ( script bytes bytes cell -- script ) { code pointwise prefix profile -- }
    code ml-dsa-check-authorization
    op-swap op-hash256 op-dup op-rot
    pointwise prefix 32 profile ml-dsa-challenge op-equalverify
    ml-dsa-bind-input ;

: ml-dsa-payment-44 ( -- script )
    bsv-empty bytes-empty bytes-empty 44 ml-dsa-payment-lock ;

: ml-dsa-payment-65 ( -- script )
    bsv-empty bytes-empty bytes-empty 65 ml-dsa-payment-lock ;

: ml-dsa-payment-87 ( -- script )
    bsv-empty bytes-empty bytes-empty 87 ml-dsa-payment-lock ;
