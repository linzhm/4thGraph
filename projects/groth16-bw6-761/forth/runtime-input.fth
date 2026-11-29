REQUIRE short-seed.fth

( Consume the single witness stack item and place p under its payload. )
: read-runtime-packet ( script cell -- script )
    swap op-depth op-1 op-numequalverify
    op-size swap bsv-num op-numequalverify
    bw6-prime bsv-num-be op-swap
;

( One 48-byte unsigned little-endian scalar, then six 96-byte proof coordinates. )
: read-runtime-statement ( script -- script )
    48 bsv-num op-split op-swap
    op-0 op-1 op-num2bin op-cat op-bin2num
    op-dup bw6-r-minus-one bsv-num-be op-1add op-lessthan op-verify
    op-toaltstack
    bsv-empty read-coordinate 6 bsv-repeat-code bsv-cat-code op-drop
    check-g1 op-toaltstack op-toaltstack
    check-g2 op-2over check-g1 op-2drop
    op-fromaltstack op-fromaltstack op-fromaltstack
;

( Compare the residual scalar to its current bit weight, consume that bit, )
( and keep scalar and weight below the mixed-add flag on altstack. )
: runtime-scalar-bit ( script -- script )
    op-2dup op-greaterthanorequal op-dup op-toaltstack
    op-if op-tuck op-sub op-swap op-endif
    op-2 op-div op-fromaltstack
    op-rot op-toaltstack op-swap op-toaltstack op-toaltstack
    jac-double op-fromaltstack
    op-if
        op-dup op-0notequal
        op-if jac-mixed-add
        op-else op-2drop op-drop jac-begin
        op-endif
    op-endif
    op-fromaltstack op-fromaltstack op-swap
;

: first-scalar-weight ( -- bytes )
    bytes-hex 010000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000
;
: runtime-ic ( script -- script )
    op-toaltstack ic1-x bsv-num-be ic1-y bsv-num-be op-0 op-1 op-0
    op-fromaltstack first-scalar-weight bsv-num-be
    bsv-empty runtime-scalar-bit 188 bsv-repeat-code bsv-cat-code
    bsv-empty runtime-scalar-bit 189 bsv-repeat-code bsv-cat-code
    op-2drop jac-discard-base
    ic0-x bsv-num-be ic0-y bsv-num-be
    op-4 op-roll op-4 op-roll op-4 op-roll
    op-dup op-0notequal
    op-if jac-add-constant
    op-else op-2drop op-drop op-1
    op-endif
;

( Compile-time key checks and the statement-independent pairing factor. )
: runtime-fixed-factor ( -- script )
    bsv-empty bw6-prime bsv-num-be
    key-ic0 op-2drop key-ic1 op-2drop key-gamma op-2drop key-delta op-2drop
    key-alpha op-negate op-1 key-beta short-single-pairing
    fp6-require-nonzero fp6-canonical op-6 op-roll op-drop
;

: runtime-gamma-pair ( script -- script )
    runtime-ic
    op-swap op-negate op-swap gamma-x bsv-num-be gamma-y bsv-num-be
    short-single-pairing
;
: runtime-ab-cd-states ( script -- script )
    prepare-c-pair short-seed-state short-state-save
    op-1 op-rot op-rot short-seed-state short-state-restore
;
: discard-runtime-pair-states ( script -- script )
    fp6-save
    bsv-empty op-2drop 10 bsv-repeat-code bsv-cat-code
    fp6-restore
;
: runtime-proof-pairings ( -- script )
    bsv-empty 624 read-runtime-packet read-runtime-statement runtime-gamma-pair fp6-save
    runtime-ab-cd-states fp6-one short-shared-rounds discard-runtime-pair-states
    fp6-restore fp6-mul
;
