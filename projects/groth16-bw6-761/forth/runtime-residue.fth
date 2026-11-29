REQUIRE runtime-input.fth

( Packet layout is the 624-byte statement and proof followed by Z in Fp6. )
: read-runtime-residue ( script -- script )
    1200 read-runtime-packet 624 bsv-num op-split op-swap op-toaltstack
    bsv-empty read-coordinate 6 bsv-repeat-code bsv-cat-code op-drop
    fp6-require-nonzero
    ( Table stores Z, Z^p, conjugate Z and conjugate of Z^p. )
    fp6-copy fp6-frobenius
    fp6-copy-base fp6-conjugate
    fp6-copy-base fp6-conjugate
    op-fromaltstack read-runtime-statement
;

( Two ten-item Miller states and an accumulator sit above the table. )
: multiply-runtime-residue-digit ( script cell -- script )
    dup 0 <
    if -1 = if 37 else 31 then
    else 1 = if 49 else 43 then
    then
    copy-fp6-at fp6-mul
;
: runtime-residue-chords ( script cell -- script )
    dup rot swap short-shared-chords swap multiply-runtime-residue-digit
;
: runtime-residue-rounds ( script -- script )
    188 0 do
        short-full-round
        i short-digit dup 0 = if drop else runtime-residue-chords then
    loop
    ( The terminal point addition contributes a vertical line in Fp3. )
    ( The residue exponent still needs the terminal -3 digit. )
    short-full-round -3 multiply-runtime-residue-digit
;
: runtime-residue-pairings ( -- script )
    bsv-empty read-runtime-residue runtime-gamma-pair fp6-save
    runtime-ab-cd-states
    ( The leading digit selects Z^p. )
    37 copy-fp6-at runtime-residue-rounds discard-runtime-pair-states
    fp6-save bsv-empty op-2drop 12 bsv-repeat-code bsv-cat-code fp6-restore
    fp6-restore fp6-mul
;
: runtime-residue-finish ( script -- script )
    fp6-mul fp6-require-nonzero fp6-require-fp3 op-drop op-1
;

( This public helper is evaluated off chain, with a witness exponent from the builder. )
: residue-witness-first ( bytes script -- bytes script )
    950 0 do
        fp6-square
        over i bytes-bit if fp6-copy-base fp6-mul then
    loop
;
: residue-witness-last ( bytes script -- bytes script )
    1901 950 do
        fp6-square
        over i bytes-bit if fp6-copy-base fp6-mul then
    loop
;
: runtime-residue-witness ( script bytes -- script )
    swap fp6-mul fp6-require-nonzero fp6-copy
    residue-witness-first residue-witness-last nip
    fp6-save fp6-drop fp6-restore fp6-canonical op-6 op-roll op-drop
;
