\ Bounded exact trigonometry, with no floating-point arithmetic.
\ Angles use the pair (numerator denominator); denominators must be positive.
\ Output is (p sign radicand denominator status), meaning
\ (p + sign * sqrt(radicand)) / denominator when status=1.
\ status: 1 exact, 0 unsupported, -1 undefined, -2 invalid input.

: trig-invalid ( cell cell -- cell cell cell cell cell )
    2drop 0 0 0 1 -2 ;
: trig-unsupported ( cell cell -- cell cell cell cell cell )
    2drop 0 0 0 1 0 ;

\ Validate before any scaling so intermediate cell arithmetic remains small.
: trig-raw-valid? ( cell cell -- cell )
    dup 1 < if 2drop 0 else
    dup 180000 > if 2drop 0 else
    over -360000 < if 2drop 0 else
    over 360000 > if 2drop 0 else
    2drop -1 then then then then ;

: trig-pi-valid? ( cell cell -- cell )
    2dup trig-raw-valid? if
        2dup 2 * negate < if 2drop 0 else
        2dup 2 * > if 2drop 0 else
        2drop -1 then then
    else 2drop 0 then ;

: trig-deg-valid? ( cell cell -- cell )
    2dup trig-raw-valid? if
        dup 1000 > if 2drop 0 else
        2dup 360 * negate < if 2drop 0 else
        2dup 360 * > if 2drop 0 else
        2drop -1 then then then
    else 2drop 0 then ;

\ Reduce a validated rational multiple of pi from [-2,2] into [0,2).
: trig-normalize ( cell cell -- cell cell )
    over 0< if dup 2 * rot + swap then
    2dup 2 * < 0= if dup 2 * rot swap - swap then ;

\ Test n/d=k/12 using cross multiplication. Both inputs are bounded.
: trig-is-twelfth? ( cell cell cell -- cell )
    * swap 12 * = ;

\ Reflect a first-half-turn angle into the first quadrant.
: trig-reflect ( cell cell -- cell cell )
    over 2 * over > if tuck swap - swap then ;

\ Negate both rational and radical numerators; 0 and error sentinels stay 0.
: trig-negate ( cell cell cell cell -- cell cell cell cell )
    2swap negate swap negate swap 2swap ;

\ Four-field internal values use denominator 0 for unsupported and -1 for undefined.
: trig-finish ( cell cell cell cell -- cell cell cell cell cell )
    dup 0= if
        2drop 2drop 0 0 0 1 0
    else
        dup 0< if 2drop 2drop 0 0 0 1 -1 else 1 then
    then ;

\ Sine on [0,pi/2]; common angles are the pi/6 and pi/4 grid.
: trig-sin-quarter ( cell cell -- cell cell cell cell )
    trig-reflect
    2dup 0 trig-is-twelfth? if 2drop 0 0 0 1 else
    2dup 2 trig-is-twelfth? if 2drop 1 0 0 2 else
    2dup 3 trig-is-twelfth? if 2drop 0 1 2 2 else
    2dup 4 trig-is-twelfth? if 2drop 0 1 3 2 else
    2dup 6 trig-is-twelfth? if 2drop 1 0 0 1 else
    2drop 0 0 0 0 then then then then then ;

\ Sine on [0,2pi), reusing the same first-quadrant table.
: trig-sin-normal ( cell cell -- cell cell cell cell )
    2dup < if trig-sin-quarter
    else tuck - swap trig-sin-quarter trig-negate then ;

\ Shift a normalized multiple of pi by pi/2, without division.
: trig-half-shift ( cell cell -- cell cell )
    over 2 * over + rot drop swap 2 * ;

\ Tangent on [0,pi/2]; pi/2 is explicitly undefined.
: trig-tan-quarter ( cell cell -- cell cell cell cell )
    2dup 0 trig-is-twelfth? if 2drop 0 0 0 1 else
    2dup 2 trig-is-twelfth? if 2drop 0 1 3 3 else
    2dup 3 trig-is-twelfth? if 2drop 1 0 0 1 else
    2dup 4 trig-is-twelfth? if 2drop 0 1 3 1 else
    2dup 6 trig-is-twelfth? if 2drop 0 0 0 -1 else
    2drop 0 0 0 0 then then then then then ;

: trig-tan-normal ( cell cell -- cell cell cell cell )
    2dup < 0= if tuck - swap then
    over 2 * over > if
        tuck swap - swap trig-tan-quarter trig-negate
    else trig-tan-quarter then ;

: sin-pi ( cell cell -- cell cell cell cell cell )
    2dup trig-pi-valid? if trig-normalize trig-sin-normal trig-finish
    else trig-invalid then ;
: cos-pi ( cell cell -- cell cell cell cell cell )
    2dup trig-pi-valid? if trig-normalize trig-half-shift trig-normalize trig-sin-normal trig-finish
    else trig-invalid then ;
: tan-pi ( cell cell -- cell cell cell cell cell )
    2dup trig-pi-valid? if trig-normalize trig-tan-normal trig-finish
    else trig-invalid then ;

\ Degrees and rational multiples of pi share the same normalization and tables.
: sin-deg ( cell cell -- cell cell cell cell cell )
    2dup trig-deg-valid? if 180 * sin-pi else trig-invalid then ;
: cos-deg ( cell cell -- cell cell cell cell cell )
    2dup trig-deg-valid? if 180 * cos-pi else trig-invalid then ;
: tan-deg ( cell cell -- cell cell cell cell cell )
    2dup trig-deg-valid? if 180 * tan-pi else trig-invalid then ;

\ Bare rational radians are distinct from rational multiples of pi. Only
\ zero is represented exactly in this finite profile.
: sin-rad ( cell cell -- cell cell cell cell cell )
    2dup trig-raw-valid? if
        over 0= if 2drop 0 0 0 1 1 else trig-unsupported then
    else trig-invalid then ;
: cos-rad ( cell cell -- cell cell cell cell cell )
    2dup trig-raw-valid? if
        over 0= if 2drop 1 0 0 1 1 else trig-unsupported then
    else trig-invalid then ;
: tan-rad ( cell cell -- cell cell cell cell cell ) sin-rad ;
