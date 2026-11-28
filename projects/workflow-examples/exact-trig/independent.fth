\ A separate caller imports precisely the same library and takes runtime inputs.
REQUIRE stdlib/math/exact-trig.fth

: independent-sin-pi ( cell cell -- cell cell cell cell cell ) sin-pi ;
: independent-cos-pi ( cell cell -- cell cell cell cell cell ) cos-pi ;
: independent-tan-pi ( cell cell -- cell cell cell cell cell ) tan-pi ;
: independent-sin-deg ( cell cell -- cell cell cell cell cell ) sin-deg ;
: independent-cos-deg ( cell cell -- cell cell cell cell cell ) cos-deg ;
: independent-tan-deg ( cell cell -- cell cell cell cell cell ) tan-deg ;
: independent-sin-rad ( cell cell -- cell cell cell cell cell ) sin-rad ;
: independent-cos-rad ( cell cell -- cell cell cell cell cell ) cos-rad ;
: independent-tan-rad ( cell cell -- cell cell cell cell cell ) tan-rad ;
