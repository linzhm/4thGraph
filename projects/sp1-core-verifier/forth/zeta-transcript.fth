REQUIRE quotient-transcript.fth

( Preserve the packet after the 12 raw guest bytes. Check the four local lookup sums. )
: sp1-core-check-local-sum ( script -- script )
    ( Skip the observed prefix and the permutation commitment after the raw public bytes. )
    op-dup 768 bsv-num op-split op-nip
    op-toaltstack op-0 op-0 op-0 op-0 op-fromaltstack
    20 0 do
        ( Add each local limb and rotate the four accumulators back to their starting order. )
        4 0 do
            sp1-decode-field op-toaltstack op-4 op-roll op-add op-fromaltstack
        loop
        56 bsv-num op-split op-nip
    loop
    op-drop
    ( Each accumulator is at most 20 times p minus 20 before reduction. )
    4 0 do
        sp1-babybear-prime bsv-num op-mod op-0 op-numequalverify
    loop
;

( A full rate block of eight canonical quotient commitment fields follows alpha. )
: sp1-core-zeta-state-with-passes ( script cell -- script ) sp1-absorb-block-with-passes ;

( Preserve all sixteen challenger lanes and the packet tail while checking a sample. )
: sp1-check-state-sample ( script bytes cell -- script )
    { code expected count }
    code count 0 do
        i 1 + script-pick-depth
        expected i 4 * 4 bytes-slice bytes>u64-le bsv-num op-numequalverify
    loop
;

( Sample zeta, first coefficient on top. Expected coefficients are regression oracles. )
: sp1-core-zeta-sample-with-passes ( bytes bytes bytes bytes cell -- script )
    { expected-public vk-preamble expected-lookup expected-alpha passes }
    bsv-empty expected-public vk-preamble 748 sp1-quotient-blocks 1 + 32 * + sp1-core-statement-sized
    sp1-core-check-local-sum
    vk-preamble sp1-core-prefix-state
    expected-lookup 8 sp1-check-state-sample
    passes sp1-core-alpha-state-with-passes
    expected-alpha 4 sp1-check-state-sample
    passes sp1-core-zeta-state-with-passes sp1-extract-sample
;

: sp1-core-zeta-check-with-passes ( bytes bytes bytes bytes bytes cell -- script )
    { expected-public vk-preamble expected-lookup expected-alpha expected-zeta passes }
    expected-public vk-preamble expected-lookup expected-alpha passes sp1-core-zeta-sample-with-passes
    4 0 do
        expected-zeta i 4 * 4 bytes-slice bytes>u64-le bsv-num op-numequalverify
    loop op-1
;
