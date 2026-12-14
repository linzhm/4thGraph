REQUIRE claim-rc2.fth

( Add the next round constant then raise to the seventh power. )
: rc2-sbox ( script -- script )
    op-add op-dup op-dup op-mul op-dup op-dup op-mul op-mul op-mul rc2-prime op-mod
;
: rc2-replace ( script -- script )
    4 0 do op-2drop loop 8 0 do op-fromaltstack loop
;
: rc2-rate ( script -- script )
    4 0 do op-toaltstack loop op-2drop op-2drop
;
: rc2-capacity ( script -- script )
    op-fromaltstack op-add rc2-prime op-mod
    op-fromaltstack op-fromaltstack op-fromaltstack
;
: rc2-finish ( script -- script )
    4 0 do op-2drop loop
;

( Compiled transcript program comes from the fixed local build, never the witness. )
: rc2-transcript-fields ( script script -- script )
    bsv-cat-code rc2-decode rc2-fields op-fromaltstack op-drop
;

( No file digest as proof. No spend until remaining identities and openings verify. )
: rc2-transcript-claim ( script script -- script )
    rc2-transcript-fields op-0 op-verify
;
