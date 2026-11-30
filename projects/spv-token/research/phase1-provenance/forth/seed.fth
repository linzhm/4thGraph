REQUIRE BSV

( Non-token pre-anchor funding for the exact-wire regtest fixture. )
bytes-param: seed-digest 32 ;
: seed ( bytes -- cell ) OP_SHA256 seed-digest OP_EQUAL ;
