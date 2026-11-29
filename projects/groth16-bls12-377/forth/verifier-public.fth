REQUIRE ./verifier.fth

( The public Miller state adds the gamma line after each delta line. )
: verify-bls377-public ( -- groth16-verified )
    bls377-read-witness
    bls377-check-a
    bls377-check-c
    bls377-check-b
    bls377-check-public
    bls377-miller-begin-public
    positive-seed
    bls377-check-b-subgroup
    bls377-multiply-fixed
    bls377-multiply-conjugate-frobenius
    bls377-require-nonzero-fp6-coset
;
