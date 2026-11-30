\ A deliberately small exact representation for exp and the real logarithm.
\ A value is (kind numerator denominator): kind 0 means numerator/denominator,
\ and kind 1 means the symbol exp(numerator/denominator).  This is a local
\ tagged representation, not the quadratic/radical result format.
\ Status is 1 exact, 0 unsupported, -1 undefined, -2 invalid.  All failed
\ operations return 0 0 1 followed by the status.  Compare status with 1
\ explicitly before using the value: negative statuses are true in Forth.
\ Fractions are not reduced.  Inputs are bounded before any arithmetic.

: exp-rational-valid? ( cell cell -- cell )
    dup 1 < if 2drop 0 else
    dup 180000 > if 2drop 0 else
    over -360000 < if 2drop 0 else
    over 360000 > if 2drop 0 else
    2drop -1 then then then then ;

\ e is the exact symbolic value exp(1), not a floating-point approximation.
: exact-e ( -- cell cell cell ) 1 1 1 ;

\ The rational exponent is stored as-is, except exp(0) is the rational 1.
: exact-exp ( cell cell -- cell cell cell cell )
    2dup exp-rational-valid? if
        over 0= if 2drop 0 1 1 1 else 1 rot rot 1 then
    else 2drop 0 0 1 -2 then ;

\ Check an exp result's status and consume it before calling exact-ln.
\ No arbitrary logarithms are evaluated or represented symbolically here.
: exact-ln ( cell cell cell -- cell cell cell cell )
    2dup exp-rational-valid? if
        rot dup 0= if
            drop
            over 0 > if
                2dup = if 2drop 0 0 1 1 else 2drop 0 0 1 0 then
            else 2drop 0 0 1 -1 then
        else
            1 = if 0 rot rot 1 else 2drop 0 0 1 -2 then
        then
    else 2drop drop 0 0 1 -2 then ;
