REQUIRE BSV
REQUIRE stdlib/wallet/pels-successor.fth

bsv-effect: poker-unsigned script -- script ;
: poker-unsigned op-0 op-1 op-num2bin op-cat op-bin2num ;

bsv-effect: poker-reverse-step script -- script ;
: poker-reverse-step
    op-size op-0notequal op-if
        op-1 op-split op-rot op-rot op-swap op-cat op-swap
    op-endif
;

bsv-effect: poker-reverse script -- script ;
: poker-reverse
    op-0 op-swap bsv-empty poker-reverse-step 32 bsv-repeat-code bsv-cat-code op-drop
;

bsv-effect: poker-order script -- script ;
: poker-order
    bytes-hex fffffffffffffffffffffffffffffffebaaedce6af48a03bbfd25e8cd0364141 bsv-num-be
;

bsv-effect: poker-low-s script -- script ;
: poker-low-s
    op-hash256 poker-reverse poker-unsigned
    bytes-hex 79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798 bsv-num-be
    op-add poker-order op-mod
    op-dup bytes-hex 7fffffffffffffffffffffffffffffff5d576e7357a4501ddfe92f46681b20a0 bsv-num-be
    op-greaterthan op-if poker-order op-swap op-sub op-endif
;

( Build the public d=k=1 ECDSA check of the supplied preimage. This key
  authenticates the digest against consensus, not a player's identity. )
bsv-effect: poker-preimage-check script -- script ;
: poker-preimage-check
    poker-low-s poker-reverse
    op-size op-1 op-num2bin bytes-hex 02 bsv-push op-swap op-cat op-swap op-cat
    op-size 34 bsv-num op-add op-1 op-num2bin bytes-hex 30 bsv-push op-swap op-cat
    bytes-hex 022079be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798 bsv-push
    op-cat op-swap op-cat bytes-hex 41 bsv-push op-cat
    bytes-hex 0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798 bsv-push
    op-checksigverify
;

: poker-read-bytes ( script cell cell -- script ) { code start count }
    code start bsv-num op-split op-nip count bsv-num op-split op-drop ;

: poker-check-game-and-fee ( script -- script )
    ( Authenticated preimage fee-outpoint amount state -> preimage amount state. )
    ( The authenticated game input comes first and the separate fee input follows. )
    op-2 op-roll op-size 36 bsv-num op-numequalverify
    op-3 op-pick 68 36 poker-read-bytes op-swap op-cat op-hash256
    op-3 op-pick 4 32 poker-read-bytes op-equalverify ;
