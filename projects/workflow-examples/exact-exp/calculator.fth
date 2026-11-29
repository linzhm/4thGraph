\ Calculator caller; the input remains dynamic in the compiled word.
REQUIRE stdlib/math/exact-exp.fth

: calc-e ( -- cell cell cell ) exact-e ;
: calc-exp ( cell cell -- cell cell cell cell ) exact-exp ;
: calc-ln ( cell cell cell -- cell cell cell cell ) exact-ln ;
: calc-ln-exp ( cell cell -- cell cell cell cell )
    exact-exp dup 1 = if drop exact-ln then ;
