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

: append-shared-external-layer ( script script -- script )
    { code reduce -- }
    code append-shared-m4
    4 0 do i append-external-column-sum loop
    24 0 do
        4 i + script-pick-depth
        4 23 i - 4 mod - script-pick-depth
        op-add reduce bsv-cat-code op-toaltstack
    loop
    14 script-drop-pairs 24 script-restore-items ;

( Consume each full-S-box lane as it is mapped, preserving cached p underneath. )
: append-consume-full-sboxes ( script cell -- script )
    { code round -- }
    code 24 0 do
        poseidon-full-constants round 24 * 23 i - + poseidon-u32-at bsv-num op-add
        append-sbox-power 24 i - append-cached-reduce op-toaltstack
    loop
    24 script-restore-items ;

( Consume each lane while retaining the single shared row sum. )
: append-consume-internal-layer ( script -- script )
    op-0 24 0 do i 1 + script-pick-depth op-add loop
    24 0 do
        op-swap poseidon-internal-diagonal 23 i - poseidon-u32-at bsv-num op-mul
        op-over op-add 25 i - append-cached-reduce op-toaltstack
    loop
    op-drop 24 script-restore-items ;

: append-profile-external ( script cell cell -- script )
    { code reduce shared -- }
    code bsv-empty reduce if 29 append-cached-reduce then
    shared if append-shared-external-layer else 1 append-external-layer then ;

: append-profile-sboxes ( script cell cell -- script )
    { code round consume -- }
    code round consume if
        append-consume-full-sboxes
    else
        bsv-empty append-sbox-power 25 append-cached-reduce append-full-sboxes
    then ;

: append-profile-internal ( script cell -- script )
    if
        append-consume-internal-layer
    else
        bsv-empty 26 append-cached-reduce append-internal-layer
    then ;

( Historical 07 flag semantics are fixed. Extra mask: 1 shared M4; 2 consume full
  S-box lanes; 4 consume internal linear lanes. Compare each pass separately. )
: measured-permutation ( cell -- script )
    { mask -- }
    bsv-empty bsv-empty op-toaltstack 24 script-append-repeated
    babybear-prime bsv-num 24 script-restore-items
    0 mask 1 and append-profile-external
    4 0 do
        i mask 2 and append-profile-sboxes
        i 3 = mask 1 and append-profile-external
    loop
    21 0 do
        i bsv-empty append-sbox-power 24 append-cached-reduce append-partial-sbox
        mask 4 and append-profile-internal
    loop
    8 4 do
        i mask 2 and append-profile-sboxes
        i 7 = mask 1 and append-profile-external
    loop
    24 bsv-num op-roll op-drop ;

: shared-m4-permutation ( -- script ) 7 measured-permutation ;

: shared-m4-accum-samples ( -- script )
    shared-m4-permutation recursion-accum-state
    4 append-rng-packet op-toaltstack 12 script-drop-pairs
    op-fromaltstack op-fromaltstack op-swap op-cat ;

: check-shared-m4-accum-samples ( -- script )
    shared-m4-accum-samples op-equal ;
