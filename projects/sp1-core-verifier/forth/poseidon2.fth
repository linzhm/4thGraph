REQUIRE stdlib/script-fragments.fth
REQUIRE round-constants.fth

: sp1-babybear-prime ( -- cell ) 2013265921 ;

: sp1-push-modulus ( script -- script ) sp1-babybear-prime bsv-num ;

( With a shared modulus immediately below the operand, copy it for MOD. )
: sp1-field-reduce ( script cell -- script ) if op-over else sp1-push-modulus then op-mod ;

: sp1-seventh-power ( script -- script )
    op-dup op-dup op-mul op-dup op-mul op-over op-mul op-swap op-dup op-mul op-mul
;

: sp1-pow-seven ( script cell -- script ) swap sp1-seventh-power swap sp1-field-reduce ;

: sp1-poseidon-restore-state ( script -- script ) 8 script-drop-pairs 16 script-restore-items ;

: sp1-m4-column ( cell cell -- cell )
    { row offset }
    row 4 / 4 * row offset + 4 mod +
;

( External layer first applies a circulant matrix with first row [2, 3, 1, 1] to each block. )
: sp1-m4-row ( script cell -- script )
    { code row }
    code 15 row - script-pick-depth op-2 op-mul
    16 row 1 sp1-m4-column - script-pick-depth op-3 op-mul op-add
    16 row 2 sp1-m4-column - script-pick-depth op-add
    16 row 3 sp1-m4-column - script-pick-depth op-add
;

( Then add the sum of the four block outputs in the column to each lane. )
: sp1-mix-column ( script cell cell -- script )
    { code lane shared-modulus }
    code 15 lane - shared-modulus + script-pick-depth
    4 0 do 16 lane 4 mod i 4 * + - shared-modulus + script-pick-depth op-add loop
    shared-modulus sp1-field-reduce
;

( For column k, k preceding sums on the stack offset the lane index. )
: sp1-append-column-sum ( script -- script )
    { code }
    code 15 script-pick-depth
    4 1 do 16 i 4 * - script-pick-depth op-add loop
;

: sp1-mix-from-column-sums ( script cell cell -- script )
    { code lane shared-modulus }
    code 19 lane - shared-modulus + script-pick-depth
    4 lane 4 mod - shared-modulus + script-pick-depth op-add shared-modulus sp1-field-reduce
;

: sp1-external-mix ( script cell -- script )
    { code passes }
    code 16 0 do 15 i - sp1-m4-row op-toaltstack loop sp1-poseidon-restore-state
    passes 8 and if 4 0 do sp1-append-column-sum loop then
    passes 1 and if sp1-push-modulus then
    16 0 do
        passes 8 and if 15 i - passes 1 and sp1-mix-from-column-sums else
            15 i - passes 1 and sp1-mix-column
        then op-toaltstack
    loop
    passes 1 and if op-drop then
    passes 8 and if 2 script-drop-pairs then
    sp1-poseidon-restore-state
;

: sp1-round-constant ( cell -- cell ) 4 * sp1-round-constants swap 4 bytes-slice bytes>u64-le ;
: sp1-sbox-modulus ( cell -- cell ) dup 2 and if drop 0 else 1 and then ;

: sp1-full-round ( script cell cell -- script )
    { code round passes }
    code passes sp1-sbox-modulus if sp1-push-modulus then
    16 0 do
        i passes sp1-sbox-modulus + script-pick-depth
        round 16 * 15 i - + sp1-round-constant bsv-num op-add
        passes 2 and if sp1-seventh-power else passes 1 and sp1-pow-seven then
        op-toaltstack
    loop
    passes sp1-sbox-modulus if op-drop then
    sp1-poseidon-restore-state passes sp1-external-mix
;

: sp1-internal-diagonal ( cell -- cell )
    { lane }
    lane 0 = if sp1-babybear-prime 2 - else
        lane 15 = if 32768 else 1 lane 1 - lshift then
    then
;

: sp1-montgomery-inverse ( -- cell ) 943718400 ;

( State, replacement lane 0 and sum. Apply the p3 Montgomery factor R^-1 mod p. )
: sp1-internal-row ( script cell cell -- script )
    { code lane passes }
    code passes 1 and if op-over else op-dup then
    lane 0 = if 2 else 18 lane - then passes 1 and + script-pick-depth
    lane sp1-internal-diagonal
    passes 4 and if sp1-montgomery-inverse * sp1-babybear-prime mod then
    bsv-num op-mul op-add
    passes 4 and 0= if sp1-montgomery-inverse bsv-num op-mul then
    passes 1 and sp1-field-reduce
;

: sp1-partial-round ( script cell cell -- script )
    { code round passes }
    code op-0 16 1 do 16 i - script-pick-depth op-add loop
    16 script-pick-depth 128 round + sp1-round-constant bsv-num op-add
    passes 2 and if sp1-seventh-power else 0 sp1-pow-seven then
    op-tuck op-add
    passes 4 and if sp1-montgomery-inverse bsv-num op-mul 0 sp1-field-reduce then
    passes 1 and if sp1-push-modulus then
    16 0 do 15 i - passes sp1-internal-row op-toaltstack loop
    passes 1 and if op-drop then
    op-2drop sp1-poseidon-restore-state
;

( Lane 0 at the bottom. Bits select shared modulus, deferred S-box reduction, )
( factored internal Montgomery sum, and external column-sum scheduling. )
: sp1-core-permute-with-passes ( script cell -- script )
    { code passes }
    code passes sp1-external-mix
    4 0 do i passes sp1-full-round loop
    13 0 do i passes sp1-partial-round loop
    8 4 do i passes sp1-full-round loop
;

: sp1-core-permute-with-modulus ( script cell -- script ) sp1-core-permute-with-passes ;
: sp1-core-permute ( script -- script ) 0 sp1-core-permute-with-modulus ;
