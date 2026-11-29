\ A calculator caller of the shared dynamic exact-angle vocabulary.
REQUIRE stdlib/math/exact-trig.fth

: calc-sin-pi ( cell cell -- cell cell cell cell cell ) sin-pi ;
: calc-cos-pi ( cell cell -- cell cell cell cell cell ) cos-pi ;
: calc-tan-pi ( cell cell -- cell cell cell cell cell ) tan-pi ;
: calc-sin-deg ( cell cell -- cell cell cell cell cell ) sin-deg ;
: calc-cos-deg ( cell cell -- cell cell cell cell cell ) cos-deg ;
: calc-tan-deg ( cell cell -- cell cell cell cell cell ) tan-deg ;
: calc-sin-rad ( cell cell -- cell cell cell cell cell ) sin-rad ;
: calc-cos-rad ( cell cell -- cell cell cell cell cell ) cos-rad ;
: calc-tan-rad ( cell cell -- cell cell cell cell cell ) tan-rad ;
