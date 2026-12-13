REQUIRE payment-inverse-core.fth

bytes-param: owner-hash160 20 ;

: payment-lock ( -- script )
    bsv-empty bsv-empty op-hash160 owner-hash160 bsv-push op-equalverify p384-lock
;
