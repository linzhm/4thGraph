REQUIRE BSV
REQUIRE e02-covenant.fth

bytes-param: action-key 33 ;
bytes-param: seat-0-key 33 ;
bytes-param: seat-1-key 33 ;
bytes-param: seat-2-key 33 ;
bytes-param: seat-3-key 33 ;
bytes-param: seat-4-key 33 ;
bytes-param: seat-5-key 33 ;

bsv-effect: settlement-fund -- script ;
: settlement-fund
    bsv-empty op-6
    seat-0-key bsv-push seat-1-key bsv-push seat-2-key bsv-push
    seat-3-key bsv-push seat-4-key bsv-push seat-5-key bsv-push
    op-6 op-checkmultisig
;

( An authorized actor signs the actual spend and exact outputs. )
bsv-effect: settlement-actor -- script ;
: settlement-actor
    bsv-empty action-key bsv-push op-checksigverify
;

bsv-effect: settlement-committed -- script ;
: settlement-committed
    poker-event-prefix op-codeseparator poker-template-guard bsv-cat-code
;

bsv-effect: settlement-committed-actor -- script ;
: settlement-committed-actor
    settlement-actor settlement-committed bsv-cat-code
;
