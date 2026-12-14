REQUIRE rc2-poseidon.fth

( Save live extension coordinates beneath later balanced permutation temporaries. )
: rc2-draw ( script -- script )
    op-4 op-pick op-toaltstack op-5 op-pick op-toaltstack
;
: rc2-draw-lookup ( script -- script )
    rc2-draw op-6 op-pick op-toaltstack op-7 op-pick op-toaltstack
;
: rc2-unpack ( script -- script )
    rc2-finish 8 0 do op-fromaltstack loop
;
: rc2-minus ( script -- script )
    op-sub rc2-prime op-add rc2-prime op-mod
;
