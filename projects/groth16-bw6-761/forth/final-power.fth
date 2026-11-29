REQUIRE folded.fth
REQUIRE joint-exponents.fth

( In Fp6*/Fp3*, conjugation gives the inverse class of a nonzero value. )
formula: fp6-conjugate ( fp fp fp fp fp fp -- fp fp fp fp fp fp )
    {: a b c d e f :}
    a 0 b int- c 0 d int- e 0 f int-
;

: copy-fp6-at ( script cell -- script )
    bsv-empty swap bsv-num op-pick 6 bsv-repeat-code bsv-cat-code
;
: fp6-joint-bases ( script -- script )
    fp6-require-nonzero
    fp6-copy fp6-frobenius fp6-mul
    ( Project with the power p+1, then retain the conjugate and Frobenius. )
    fp6-copy fp6-frobenius fp6-save fp6-conjugate fp6-restore
;

: joint-digit ( cell -- cell )
    dup bw6-joint-a swap 1 bytes-window-at
    swap bw6-joint-b swap 1 bytes-window-at 2 * +
;
: joint-multiply ( script cell -- script )
    ( Below the accumulator sit X, Y and X*Y in that order. )
    dup 0 =
    if drop
    else
        5 swap - 6 * 1 - copy-fp6-at fp6-mul
    then
;
: joint-power-rounds ( script -- script )
    572 0 do
        fp6-square
        571 i - joint-digit joint-multiply
    loop
;
: folded-joint-finish ( script -- script )
    fp6-mul fp6-joint-bases
    fp6-copy-base fp6-copy-base fp6-mul
    ( The leading digit selects Y. )
    fp6-copy-base joint-power-rounds
    fp6-save fp6-drop fp6-drop fp6-drop fp6-restore
    fp6-require-fp3
    op-drop op-1
;

: joint-window-digit ( cell -- cell )
    dup bw6-joint-a swap 2 bytes-window-at
    swap bw6-joint-b swap 2 bytes-window-at 4 * +
;

( The table index encodes the X power in its low two bits and the Y power in its high two bits. )
: window-append-x ( script cell -- script )
    3 + 6 * 1 -
    swap fp6-copy swap copy-fp6-at fp6-mul
;
: window-append-y ( script cell -- script )
    2 + 6 * 1 -
    swap 23 copy-fp6-at swap copy-fp6-at fp6-mul
;
: joint-window-table ( script -- script )
    fp6-one
    4 1 do i window-append-x loop
    4 window-append-y
    8 5 do i window-append-x loop
    8 window-append-y
    12 9 do i window-append-x loop
    12 window-append-y
    16 13 do i window-append-x loop
;
: joint-window-multiply ( script cell -- script )
    dup 0 =
    if drop
    else
        17 swap - 6 * 1 - copy-fp6-at fp6-mul
    then
;
: joint-window-rounds ( script -- script )
    286 0 do
        fp6-square fp6-square
        570 i 2 * - joint-window-digit joint-window-multiply
    loop
;
: folded-window-finish ( script -- script )
    fp6-mul fp6-joint-bases joint-window-table
    ( The leading digit selects T[4], which is Y. )
    71 copy-fp6-at joint-window-rounds
    fp6-save
    bsv-empty op-2drop 54 bsv-repeat-code bsv-cat-code
    fp6-restore fp6-require-fp3
    op-drop op-1
;
