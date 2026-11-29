REQUIRE BSV

( Each round squares the accumulator and multiplies the A/B and -C/delta lines. )
: miller-double ( miller-ready -- miller-doubled )
    bls377-fp12-square
    bls377-b-tangent
    bls377-delta-tangent
;

: zero-bit ( miller-ready -- miller-ready )
    miller-double
    bls377-finish-zero
;

: one-bit ( miller-ready -- miller-ready )
    miller-double
    bls377-b-chord
    bls377-delta-chord
    bls377-mix-hint
    bls377-finish-one
;

: eight-zero-bits ( miller-ready -- miller-ready )
    zero-bit zero-bit zero-bit zero-bit zero-bit zero-bit zero-bit zero-bit
;

( The positive seed 0x8508c00000000001, MSB first without the leading one. )
: positive-seed ( miller-ready -- miller-ready )
    zero-bit zero-bit zero-bit zero-bit one-bit zero-bit one-bit zero-bit
    zero-bit zero-bit zero-bit one-bit zero-bit zero-bit zero-bit one-bit
    one-bit zero-bit zero-bit zero-bit zero-bit zero-bit zero-bit zero-bit
    eight-zero-bits eight-zero-bits eight-zero-bits eight-zero-bits
    zero-bit zero-bit zero-bit zero-bit zero-bit zero-bit one-bit
;

: verify-bls377-proof ( -- groth16-verified )
    bls377-read-witness
    bls377-check-a
    bls377-check-c
    bls377-check-b
    bls377-miller-begin
    positive-seed
    bls377-check-b-subgroup
    bls377-multiply-fixed
    bls377-multiply-conjugate-frobenius
    bls377-require-nonzero-fp6-coset
;
