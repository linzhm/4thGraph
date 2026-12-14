REQUIRE ./next-transcript.fth

: double-top ( script -- script ) op-dup op-add ;

( Consume one M4 block, preserve lower groups, and export y3..y0 to altstack. )
( Shared sums use the same integer matrix as poseidon-m4. Mod p is unchanged. )
: append-shared-m4-block ( script -- script )
    3 script-pick-depth 3 script-pick-depth op-add
    2 script-pick-depth 2 script-pick-depth op-add
    4 script-pick-depth double-top op-over op-add
    3 script-pick-depth double-top 3 script-pick-depth op-add
    2 script-pick-depth double-top double-top op-over op-add
    4 script-pick-depth double-top double-top 3 script-pick-depth op-add
    op-over op-toaltstack
    3 script-pick-depth 2 script-pick-depth op-add op-toaltstack
    op-dup op-toaltstack
    2 script-pick-depth op-add op-toaltstack
    4 script-drop-pairs op-drop ;

: shared-m4-block ( -- script )
    bsv-empty append-shared-m4-block 4 script-restore-items ;

: append-shared-m4 ( script -- script )
    bsv-empty append-shared-m4-block 6 script-append-repeated
    24 script-restore-items ;

: append-profile-m4 ( script cell cell cell -- script )
    { code reduce shared consume -- }
    code shared if append-shared-m4 else 1 append-m4 then
    4 0 do i append-external-column-sum loop
    24 0 do
        consume if 4 bsv-num op-roll else 4 i + script-pick-depth then
        4 23 i - 4 mod - script-pick-depth
        op-add
        reduce if consume if 28 i - else 29 then append-cached-reduce then
        op-toaltstack
    loop
    consume if 2 else 14 then script-drop-pairs 24 script-restore-items ;

( Consume each full-S-box lane as it is mapped, preserving cached p underneath. )
: append-consume-full-sboxes ( script cell -- script )
    { code round -- }
    code 24 0 do
        poseidon-full-constants round 24 * 23 i - + poseidon-u32-at bsv-num op-add
        append-sbox-power 24 i - append-cached-reduce op-toaltstack
    loop
    24 script-restore-items ;

( Preserve the sum and apply each diagonal coefficient to its original lane. )
: append-profile-internal ( script cell cell cell -- script )
    { code rotated consume reduce -- }
    code op-0 24 0 do i 1 + script-pick-depth op-add loop
    24 0 do
        consume if op-swap else i 1 + script-pick-depth then
        poseidon-internal-diagonal rotated if 24 i - 24 mod else 23 i - then poseidon-u32-at bsv-num op-mul
        op-over op-add
        reduce if consume if 25 i - else 26 then append-cached-reduce then
        op-toaltstack
    loop
    op-drop consume 0= if 12 script-drop-pairs then 24 script-restore-items ;

( Keep lane 0 on top across partial rounds. Restore the external layer's order once. )
: append-profile-partial-rounds ( script cell cell cell -- script )
    { code rotated consume period -- }
    code rotated if 23 bsv-num op-roll then
    21 0 do
        rotated if
            poseidon-partial-constants i poseidon-u32-at
            bsv-empty append-sbox-power 24 append-cached-reduce append-round-sbox
        else
            i bsv-empty append-sbox-power 24 append-cached-reduce append-partial-sbox
        then
        ( Retain canonical lanes at the end of each group and before the external layer. )
        rotated consume i 1 + period mod 0= i 20 = or append-profile-internal
    loop
    rotated if bsv-empty op-swap op-toaltstack 23 script-append-repeated 23 script-restore-items then ;

: append-profile-external ( script cell cell -- script )
    { code reduce mask -- }
    code mask 17 and if
        reduce mask 1 and mask 16 and append-profile-m4
    else
        bsv-empty reduce if 29 append-cached-reduce then 1 append-external-layer
    then ;

: append-profile-sboxes ( script cell cell -- script )
    { code round consume -- }
    code round consume if
        append-consume-full-sboxes
    else
        bsv-empty append-sbox-power 25 append-cached-reduce append-full-sboxes
    then ;

( Extra mask: 1 shared M4; 2 consume full S-box lanes; 4 consume internal lanes;
  8 keep partial-round lane order; 16 consume external lanes after the column sums. )
range: partial-reduction-period cell 1 4 ;

: measured-periodic-permutation ( cell cell -- script )
    { mask period -- }
    period check-range partial-reduction-period drop
    bsv-empty bsv-empty op-toaltstack 24 script-append-repeated
    babybear-prime bsv-num 24 script-restore-items
    0 mask append-profile-external
    4 0 do
        i mask 2 and append-profile-sboxes
        i 3 = mask append-profile-external
    loop
    mask 8 and mask 4 and period append-profile-partial-rounds
    8 4 do
        i mask 2 and append-profile-sboxes
        i 7 = mask append-profile-external
    loop
    24 bsv-num op-roll op-drop ;

: measured-permutation ( cell -- script ) 1 measured-periodic-permutation ;

: shared-m4-permutation ( -- script ) 7 measured-permutation ;
: rotated-m4-permutation ( -- script ) 15 measured-permutation ;

: append-sample-packet ( script -- script )
    recursion-accum-state
    4 append-rng-packet op-toaltstack 12 script-drop-pairs
    op-fromaltstack op-fromaltstack op-swap op-cat ;

: shared-m4-accum-samples ( -- script )
    shared-m4-permutation append-sample-packet ;

: check-shared-m4-accum-samples ( -- script )
    shared-m4-accum-samples op-equal ;

: check-rotated-m4-accum-samples ( -- script )
    rotated-m4-permutation append-sample-packet op-equal ;

: check-periodic-accum-samples ( cell cell -- script )
    measured-periodic-permutation append-sample-packet op-equal ;

: check-compact-accum-samples ( -- script )
    31 3 check-periodic-accum-samples ;
