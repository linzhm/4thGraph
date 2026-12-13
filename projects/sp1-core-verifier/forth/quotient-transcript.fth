REQUIRE core-prefix.fth

( One commitment of eight fields and 20 chip records of 18 fields each. )
: sp1-quotient-blocks ( -- cell ) 46 ;

( Continue from the prefix state with a packet tail on top. )
: sp1-core-alpha-state-with-passes ( script cell -- script )
    { code passes }
    code bsv-empty passes sp1-absorb-block-with-passes sp1-quotient-blocks script-append-repeated
;

( Discard the packet tail and capacity lanes. Return four coefficients, first on top. )
: sp1-extract-sample ( script -- script )
    op-drop bsv-empty op-toaltstack 4 script-append-repeated
    6 script-drop-pairs 4 script-restore-items
;

: sp1-core-quotient-challenge-with-passes ( script cell -- script )
    sp1-core-alpha-state-with-passes sp1-extract-sample
;

: sp1-core-quotient-challenge-with-modulus ( script cell -- script ) sp1-core-quotient-challenge-with-passes ;
: sp1-core-quotient-challenge ( script -- script ) 0 sp1-core-quotient-challenge-with-modulus ;

( The expected challenges are SDK test oracles. The continued state stays on stack. )
: sp1-core-quotient-check-with-passes ( bytes bytes bytes bytes cell -- script )
    { expected-public vk-preamble expected-lookup expected-alpha passes }
    bsv-empty expected-public vk-preamble 748 sp1-quotient-blocks 32 * + sp1-core-statement-sized
    vk-preamble sp1-core-prefix-state
    8 0 do
        i 1 + script-pick-depth
        expected-lookup i 4 * 4 bytes-slice bytes>u64-le bsv-num op-numequalverify
    loop
    passes sp1-core-quotient-challenge-with-passes
    4 0 do
        expected-alpha i 4 * 4 bytes-slice bytes>u64-le bsv-num op-numequalverify
    loop op-1
;

: sp1-core-quotient-check-with-modulus ( bytes bytes bytes bytes cell -- script ) sp1-core-quotient-check-with-passes ;
: sp1-core-quotient-check ( bytes bytes bytes bytes -- script ) 0 sp1-core-quotient-check-with-modulus ;
