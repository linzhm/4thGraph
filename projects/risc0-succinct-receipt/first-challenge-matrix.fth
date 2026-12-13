REQUIRE ./first-challenge.fth

( Flags: 1 cached modulus, 2 delayed external reduction, 4 compact M4 schedule. )
bytes-param: optimization-mask 1 ;

: matrix-permutation ( -- script )
    optimization-mask bytes>u64-le
    dup 2 and 0<> over 4 and 0<> rot 1 and if
        cached-modulus-permutation-options
    else
        deferred-permutation-options
    then ;

: check-first-transcript-challenge-matrix ( -- script )
    bsv-empty matrix-permutation append-first-transcript-challenge op-equal ;
