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

( The t1 bytes follow the 24-byte tag, 32-byte template hash and 32-byte rho
  in the public-key header. Save t1 while authorization checks the original
  three-item witness, then put it above the signature for the verifier. )
: ml-dsa-polynomial-t1-payment-lock ( script bytes bytes cell -- script )
    { code operands prefix profile | header-prefix -- }
    88 to header-prefix
    code op-size profile ml-dsa-bsv-profile 0 bytes-index polynomial-bsv-t1-size *
    header-prefix + bsv-num op-numequalverify
    header-prefix bsv-num op-split op-nip op-toaltstack
    ml-dsa-check-authorization
    op-fromaltstack op-fromaltstack op-fromaltstack
    op-swap op-toaltstack op-swap op-toaltstack op-toaltstack
    op-swap op-hash256 op-dup op-rot op-fromaltstack
    operands prefix 32 profile 2 ml-dsa-challenge-for-layout op-equalverify
    ml-dsa-bind-input ;

: ml-dsa-polynomial-t1-payment-44 ( -- script )
    bsv-empty bytes-empty bytes-empty 44 ml-dsa-polynomial-t1-payment-lock ;

: ml-dsa-polynomial-t1-payment-65 ( -- script )
    bsv-empty bytes-empty bytes-empty 65 ml-dsa-polynomial-t1-payment-lock ;

: ml-dsa-polynomial-t1-payment-87 ( -- script )
    bsv-empty bytes-empty bytes-empty 87 ml-dsa-polynomial-t1-payment-lock ;
