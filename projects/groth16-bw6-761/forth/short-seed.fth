REQUIRE final-power.fth
REQUIRE short-seed-constants.fth

formula: short-affine-frobenius ( fp fp fp -- fp fp )
    {: x y coefficient :}
    x coefficient int* int-from-bottom 0 prime int-rem
    0 y int-
;

( State bottom to top is Frobenius Q, evaluation point, Q and T. )
( T starts at Frobenius Q for the leading signed digit. )
: short-seed-state ( script -- script )
    pairing-evaluation-point op-2dup short-frobenius-x bsv-num-be short-affine-frobenius
    bsv-empty op-6 op-roll 5 bsv-repeat-code bsv-cat-code
    op-6 op-pick op-6 op-pick op-1
;

: use-other-base ( script -- script )
    ( Save the three T coordinates and the six running coefficients. )
    bsv-empty op-toaltstack 9 bsv-repeat-code bsv-cat-code
    ( Swap the two affine bases around the evaluation point. )
    bsv-empty op-6 op-roll 5 bsv-repeat-code bsv-cat-code
    op-4 op-roll op-4 op-roll
    bsv-empty op-fromaltstack 9 bsv-repeat-code bsv-cat-code
;
: short-state-swap ( script -- script )
    bsv-empty 25 bsv-num op-roll 10 bsv-repeat-code bsv-cat-code
    bsv-empty op-15 op-roll 6 bsv-repeat-code bsv-cat-code
;
: short-chord ( script cell -- script )
    dup -1 <
    if drop use-other-base subtract-base-line use-other-base
    else
        dup 1 >
        if drop use-other-base tate-chord fp6-mul-line use-other-base
        else
            0 <
            if subtract-base-line else tate-chord fp6-mul-line then
        then
    then
;

: short-digit ( cell -- cell )
    short-seed-digits swap bytes-at 4 -
;

: short-single-rounds ( script -- script )
    188 0 do
        tate-double-step
        i short-digit dup 0 = if drop else short-chord then
    loop
    ( The final mixed add is vertical and vanishes in the quotient. )
    tate-double-step
;
: short-full-round ( script -- script )
    tate-tangent fp6-square-mul-line
    short-state-swap tate-tangent fp6-mul-line
;
: short-shared-chords ( script cell -- script )
    dup rot swap short-chord short-state-swap swap short-chord
;
: short-shared-rounds ( script -- script )
    188 0 do
        short-full-round
        i short-digit dup 0 = if drop else short-shared-chords then
    loop
    short-full-round
;
: short-single-pairing ( script -- script )
    op-2 op-pick op-0notequal op-if
        short-seed-state fp6-one short-single-rounds fp6-save
        bsv-empty op-2drop 5 bsv-repeat-code bsv-cat-code
        fp6-restore
    op-else
        op-2drop op-2drop op-drop fp6-one
    op-endif
;

: short-state-save ( script -- script )
    bsv-empty op-toaltstack 10 bsv-repeat-code bsv-cat-code
;
: short-state-restore ( script -- script )
    bsv-empty op-fromaltstack 10 bsv-repeat-code bsv-cat-code
;
