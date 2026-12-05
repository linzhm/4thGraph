REQUIRE payment-core.fth

bytes-param: owner-sha256 32 ;

: payment-lock ( -- script )
    bsv-empty bsv-empty op-sha256 owner-sha256 bsv-push op-equalverify p384-lock
;
