REQUIRE ./first-challenge-matrix.fth
REQUIRE ./claim.fth

( Runtime stack: leaf index siblings -- parent next-index remaining-siblings. )
: append-control-path-step ( script script -- script )
    { code permutation -- }
    code 32 bsv-num op-split op-toaltstack
    op-swap op-dup op-2 op-mod
    op-swap op-2 op-div op-toaltstack
    op-if op-swap op-endif op-cat
    permutation append-next-merkle-parent op-drop
    op-fromaltstack op-fromaltstack ;

( Consume metadata below the 24 RNG cells. Preserve the computed code root for absorption. )
: control-code-check ( script -- script )
    { permutation -- }
    bsv-empty op-dup op-toaltstack
    25 bsv-num op-roll
    32 bsv-num op-split op-toaltstack op-over op-equalverify
    op-fromaltstack 4 bsv-num op-split op-toaltstack script-le-unsigned
    op-dup 256 bsv-num op-lessthan op-verify op-fromaltstack
    bsv-empty permutation append-control-path-step 8 script-append-repeated
    op-2drop
    bytes-hex e6feef13db7aed4a731c7b0852de1f5c89b137726073f625d05333184d3a551d bsv-push op-equalverify
    op-fromaltstack ;

( Runtime stack: 24 RNG cells -- same cells followed by the requested u32 bytes. )
: append-rng-packet ( script cell -- script )
    { code count -- }
    code op-0
    count 0 do 24 i - script-pick-depth 4 bsv-num op-num2bin op-cat loop ;

( Runtime stack: journal payload -- 24 RNG cells, with the packed mix on the altstack. )
( Payload: 3204 seal bytes, control id, index, then 8 sibling digests. )
: recursion-accum-state ( script -- script )
    { permutation -- }
    bsv-empty op-size 3496 bsv-num op-numequalverify
    op-dup 128 bsv-num op-split op-drop op-swap op-toaltstack
    check-claim-output bsv-cat-code op-verify op-fromaltstack
    3204 bsv-num op-split op-swap 2180 bsv-num op-split op-toaltstack
    permutation dup control-code-check append-code-data-state

    ( Read 16 then four cells for MIX_SIZE=20. The first permutation refills the rate. )
    16 append-rng-packet op-toaltstack permutation bsv-cat-code
    4 append-rng-packet op-fromaltstack op-swap op-cat

    ( Fold the accumulator row. Switching back from squeezing requires a permutation before absorb. )
    op-fromaltstack op-swap op-toaltstack
    permutation append-trace-root op-toaltstack permutation bsv-cat-code
    op-fromaltstack permutation append-transcript-absorb ;

( Runtime stack: journal payload -- 96 sample bytes. )
: recursion-accum-samples ( -- script )
    matrix-permutation recursion-accum-state
    ( random_ext_elem reads four ordinary field cells for the constraint mix. )
    4 append-rng-packet op-toaltstack 12 script-drop-pairs
    op-fromaltstack op-fromaltstack op-swap op-cat ;

( Compare only after all raw-input computations. The expected bytes are an oracle for replay. )
: check-recursion-accum-samples ( -- script )
    recursion-accum-samples op-equal ;
