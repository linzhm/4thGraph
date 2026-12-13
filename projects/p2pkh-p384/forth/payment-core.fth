REQUIRE stdlib/wallet/r1-points.fth
REQUIRE payment-constants.fth

( Reuse the R1 a=-3 projective kernels. They take p and 3b from the
  bottom of the runtime stack. )

: p384-uint ( script -- script )
    47 0 DO r1-reverse-byte LOOP
    47 0 DO r1-append-byte LOOP
    r1-le-unsigned
;

: p384-unpack ( script script -- script )
    ( Runtime: payload digest -- p r s x y z inverse. )
    swap r1-uint256be op-toaltstack
    op-size 241 bsv-num op-numequalverify
    97 bsv-num op-split op-swap op-dup swap bsv-cat-code
    op-1 op-split op-swap op-4 op-equalverify
    48 bsv-num op-split p384-uint op-toaltstack p384-uint op-toaltstack
    96 bsv-num op-split r1-le-unsigned op-toaltstack
    48 bsv-num op-split p384-uint op-toaltstack p384-uint
    p384-field op-swap
    op-fromaltstack op-fromaltstack op-fromaltstack op-fromaltstack op-fromaltstack
    op-3 op-roll
;

: p384-check-fields ( script -- script )
    ( Require canonical Q on y² = x³ - 3x + b and 0 < r, s, inverse < n. )
    5 bsv-num op-pick op-1 p384-order op-within op-verify
    op-4 op-pick op-1 p384-order op-within op-verify
    op-3 op-pick op-0 p384-field op-within op-verify
    op-2 op-pick op-0 p384-field op-within op-verify
    op-dup op-1 p384-order op-within op-verify
    op-dup 5 bsv-num op-pick op-mul p384-order op-mod op-1 op-numequalverify
    op-2 op-pick op-dup r1-m
    op-4 op-pick op-dup op-dup r1-m op-3 op-sub r1-m p384-b op-add r1-pos
    op-numequalverify
;

: p384-pick-point ( script cell -- script )
    swap over bsv-num op-pick over bsv-num op-pick swap bsv-num op-pick
;

: p384-window ( script -- script )
    p384-generator-table bsv-cat-code
    op-0 op-1 op-0 op-fromaltstack op-fromaltstack op-1
    op-3dup -1 r1-double-point-with
    7 0 DO
        op-3dup i 6 * 8 + p384-pick-point r1-add-points
        i 6 < IF i 3 * 5 + p384-pick-point -1 r1-double-point-with THEN
    LOOP
    op-fromaltstack op-fromaltstack op-swap
    bsv-empty r1-digits-split4 96 bsv-repeat-code bsv-cat-code
    op-2drop op-0 op-1 op-0
    bsv-empty -1 r1-step-split4-with 96 bsv-repeat-code bsv-cat-code
;

: p384-verify-point ( script -- script )
    op-dup op-2 op-pick op-mul p384-order op-mod op-toaltstack
    5 bsv-num op-pick op-mul p384-order op-mod op-toaltstack
    op-drop op-rot op-drop op-toaltstack op-toaltstack
    p384-three-b op-swap p384-window
    op-dup op-verify r1-normalize-endpoint
    ( p < 2n. Compare the affine x against r and the in-field r+n case. )
    op-dup r1-copy-r-low r1-m op-3 op-pick op-numequal op-toaltstack
    r1-copy-r-high p384-order op-add op-dup p384-field op-lessthan op-toaltstack
    op-1 op-pick r1-m op-3 op-pick op-numequal op-fromaltstack op-booland
    op-fromaltstack op-boolor op-verify
    r1-clear-points
;

: p384-lock ( script script -- script )
    ( The second build argument checks the owner commitment. )
    ( Runtime witness: SIGHASH preimage, Q || r || s || inverse, companion flag. )
    swap p384-authorize
    op-over op-hash256 op-dup op-toaltstack op-rot op-drop
    swap p384-unpack p384-check-fields p384-verify-point
    op-fromaltstack p384-bind
;
