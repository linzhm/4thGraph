\ A separate caller imports the same runtime-parameterized library.
REQUIRE stdlib/math/exact-exp.fth

: independent-e ( -- cell cell cell ) exact-e ;
: independent-exp ( cell cell -- cell cell cell cell ) exact-exp ;
: independent-ln ( cell cell cell -- cell cell cell cell ) exact-ln ;
: independent-ln-exp ( cell cell -- cell cell cell cell )
    exact-exp dup 1 = if drop exact-ln then ;
