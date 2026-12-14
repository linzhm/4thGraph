REQUIRE settle-v8-globals.fth
REQUIRE stdlib/wallet/pels-successor.fth

bytes-param: approved-auction-context 32 ;

( Input: witness without slots 2 and 3, journal, authenticated preimage, state. )
( The native path owns authentication of the ALL preimage and locking state. )
: settle-v8-groth16-inputs ( script -- script )
    op-2 op-pick 40 64 v8-range
    op-3 op-pick 136 44 v8-range op-cat
    op-3 op-pick 368 212 v8-range op-cat
    op-sha256 approved-auction-context bsv-push op-equalverify
    op-over op-size 52 bsv-num op-sub op-split pels-assert-all op-drop
    pels-read-script-code op-sha256
    op-3 op-pick 104 32 v8-range op-equalverify
    op-dup 0 1 v8-range op-bin2num
    op-2 op-pick 100 4 v8-range op-bin2num op-numequalverify

    ( Save slot 4, the prepared point, 390 subgroup limbs and 8 proof coordinates. )
    401 0 do op-3 op-roll op-toaltstack loop
    settle-v8-claim op-nip op-nip
    16 bsv-num op-split
    ( SDK treats each half as an unsigned little-endian scalar. )
    bytes-hex 00 bsv-push op-cat op-bin2num op-swap
    bytes-hex 00 bsv-push op-cat op-bin2num op-swap
    401 0 do op-fromaltstack loop ;
