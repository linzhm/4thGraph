REQUIRE verifier.fth
REQUIRE square-line.fth

( Encode the signed reductions as nonnegative field elements at build time. )
formula: fp6-canonical ( fp fp fp fp fp fp -- fp fp fp fp fp fp )
    {: a b c d e f :}
    int-from-bottom 0 prime let p
    a p int+ p int-rem
    b p int+ p int-rem
    c p int+ p int-rem
    d p int+ p int-rem
    e p int+ p int-rem
    f p int+ p int-rem
;

( This fragment runs on public compile-time inputs. Check all six key points. )
( The two fixed pairings use the same twist and loop scalar as the proof. )
: fixed-miller-factor ( -- script )
    bsv-empty bw6-prime bsv-num-be
    key-delta op-2drop
    key-alpha op-negate op-1 key-beta tate-pairing fp6-save
    key-input op-swap op-negate op-swap key-gamma tate-pairing
    fp6-restore fp6-mul fp6-require-nonzero fp6-canonical
    op-6 op-roll op-drop
;

: checked-proof ( script -- script )
    read-proof
    check-g1 op-toaltstack op-toaltstack
    check-g2
    op-2over check-g1 op-2drop
    op-fromaltstack op-fromaltstack
;

: prepare-c-pair ( script -- script )
    op-negate op-1 delta-x bsv-num-be delta-y bsv-num-be
;

: folded-sequential-proof ( -- script )
    bsv-empty checked-proof prepare-c-pair tate-pairing fp6-save
    op-1 op-rot op-rot tate-pairing
    fp6-restore fp6-mul
;

: tate-state-save ( script -- script )
    bsv-empty op-toaltstack 8 bsv-repeat-code bsv-cat-code
;
: tate-state-restore ( script -- script )
    bsv-empty op-fromaltstack 8 bsv-repeat-code bsv-cat-code
;
: tate-state-swap ( script -- script )
    ( Move the lower eight-item state above the upper state and accumulator. )
    bsv-empty 21 bsv-num op-roll 8 bsv-repeat-code bsv-cat-code
    ( Restore the accumulator to the top. )
    bsv-empty op-13 op-roll 6 bsv-repeat-code bsv-cat-code
;

( The state order may flip. Each transition applies to both states. )
: second-tangent ( script -- script )
    tate-state-swap tate-tangent fp6-mul-line
;
: shared-square-round ( -- script )
    bsv-empty tate-double-step second-tangent
;
: shared-fused-round ( -- script )
    bsv-empty tate-tangent fp6-square-mul-line second-tangent
;
: shared-chords ( script -- script )
    tate-chord fp6-mul-line
    tate-state-swap tate-chord fp6-mul-line
;

: shared-loop ( script -- script )
    ( Build stack holds the exponent, round fragment, and emitted code. )
    bw6-r-minus-one swap bsv-empty
    376 0 do
        over bsv-cat-code
        rot dup i bytes-bit
        if swap shared-chords swap then
        rot rot
    loop nip nip
;

: flip-base-y ( script -- script )
    ( Nine items sit above the base point's y-coordinate. )
    bsv-empty op-toaltstack 9 bsv-repeat-code bsv-cat-code
    op-negate
    bsv-empty op-fromaltstack 9 bsv-repeat-code bsv-cat-code
;
: subtract-base-line ( script -- script )
    flip-base-y tate-chord fp6-mul-line flip-base-y
;
: shared-subtractions ( script -- script )
    subtract-base-line tate-state-swap subtract-base-line
;
: shared-signed-loop ( script -- script )
    ( Digits of r-1 in non-adjacent form, excluding the leading one. )
    ( The extra f_-1 factor is a vertical line inverse in Fp3. )
    bw6-r-minus-one swap bsv-empty
    377 0 do
        over bsv-cat-code
        rot dup i bytes-naf-digit dup 0 =
        if drop
        else
            0 < if swap shared-subtractions swap else swap shared-chords swap then
        then
        rot rot
    loop nip nip
;

: start-shared-tate ( -- script )
    bsv-empty checked-proof prepare-c-pair
    pairing-evaluation-point jac-begin tate-state-save
    op-1 op-rot op-rot pairing-evaluation-point jac-begin
    tate-state-restore fp6-one
;
: finish-shared-tate ( script -- script )
    fp6-save
    bsv-empty op-2drop 8 bsv-repeat-code bsv-cat-code
    fp6-restore
;

: folded-shared-proof ( -- script )
    start-shared-tate shared-square-round shared-loop bsv-cat-code finish-shared-tate
;
: folded-shared-fused-proof ( -- script )
    start-shared-tate shared-fused-round shared-signed-loop bsv-cat-code finish-shared-tate
;
: folded-shared-signed-proof ( -- script )
    start-shared-tate shared-square-round shared-signed-loop bsv-cat-code finish-shared-tate
;

: push-fixed-coefficient ( script bytes -- script )
    bsv-num-be
;
: folded-finish ( script -- script )
    fp6-mul require-pairing-identity
    op-drop op-1
;
