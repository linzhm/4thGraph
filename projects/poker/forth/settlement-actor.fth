REQUIRE BSV

bytes-param: action-key 33 ;

( An authorized actor signs the actual spend and exact outputs. )
bsv-effect: settlement-actor -- script ;
: settlement-actor
    bsv-empty action-key bsv-push op-checksigverify
;
