REQUIRE BSV
REQUIRE e02-covenant.fth
REQUIRE stdlib/script-fragments.fth

bytes-param: raise-actor 33 ;
bytes-param: raise-output-prefix 12 ;
bytes-param: raise-state-prefix 39 ;
bytes-param: raise-output-suffix 208 ;
bytes-param: raise-amount-sequence 12 ;

( Input: 8-byte total. Derive the four dynamic members of the successor. )
bsv-effect: raise-next-fields -- script ;
: raise-next-fields
    bsv-empty op-size op-8 op-numequalverify script-le-unsigned
    op-dup 4000 bsv-num 10001 bsv-num op-within op-verify
    op-dup op-8 op-num2bin
    op-over 2000 bsv-num op-sub op-8 op-num2bin op-cat
    op-over 10000 bsv-num op-swap op-sub op-8 op-num2bin op-cat
    op-swap op-8 op-num2bin op-cat
;

bsv-effect: raise-guard -- script ;
: raise-guard
    raise-next-fields
    raise-state-prefix bsv-push op-swap op-cat
    raise-output-prefix bsv-push op-swap op-cat
    raise-output-suffix bsv-push op-cat op-hash256

    ( Authenticate the final 52 bytes of the actual input's ForkID preimage. )
    op-over op-size 52 bsv-num op-sub op-split op-nip
    12 bsv-num op-split 32 bsv-num op-split
    bytes-hex 0000000041000000 bsv-push op-equalverify
    op-rot op-equalverify
    raise-amount-sequence bsv-push op-equalverify
    poker-preimage-check op-1
;

( Unlocking witness: guard preimage, little-endian total, native actor signature. )
bsv-effect: raise-lock -- script ;
: raise-lock
    bsv-empty op-dup op-size op-1sub op-split op-nip
    bytes-hex 41 bsv-push op-equalverify
    raise-actor bsv-push op-checksigverify op-codeseparator
    raise-guard bsv-cat-code
;
