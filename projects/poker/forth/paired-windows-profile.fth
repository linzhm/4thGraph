REQUIRE proof-repetition.fth

: poker-proof-doublings ( -- cell ) 7 ;
: poker-proof-repetitions ( -- cell ) 1 poker-proof-doublings lshift ;
