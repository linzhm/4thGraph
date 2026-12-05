REQUIRE BSV

( Shared a=-3 point kernels. The runtime stack supplies p and 3b.
  The doubling and window words take a build-time optimization flag. )

: r1-le-unsigned ( script -- script )
    bytes-hex 00 bsv-push op-cat op-bin2num
;

: r1-reverse-byte ( script -- script )
    op-1 op-split op-swap op-toaltstack
;

: r1-append-byte ( script -- script )
    op-fromaltstack op-cat
;

: r1-reverse32 ( script -- script )
    bsv-empty r1-reverse-byte 31 bsv-repeat-code bsv-cat-code
    bsv-empty r1-append-byte 31 bsv-repeat-code bsv-cat-code
;

: r1-uint256be ( script -- script )
    r1-reverse32 bytes-hex 00 bsv-push op-cat op-bin2num
;

: r1-f ( script -- script )
    op-depth op-1sub op-pick op-mod
;

: r1-m ( script -- script )
    op-mul r1-f
;

: r1-pos ( script -- script )
    op-depth op-1sub op-pick op-tuck op-mod op-over op-add op-swap op-mod
;

: r1-double-point-with ( script cell -- script )
    ( Infinity preserves the input point. The branch consumes only this copy. )
    swap op-dup over if op-if else op-0notequal op-if then
    ( Use y and z twice to compute s = 2*y*z and leave the input point in place. )
    swap if op-2dup else op-over op-over then op-mul op-dup op-add
    op-dup op-over op-mul op-over op-mul op-depth op-1sub op-pick op-mod
    op-over op-4 op-roll op-mul op-4 op-pick op-over op-mul op-dup op-add op-3 op-6 op-pick op-6
    op-pick op-sub op-7 op-roll op-7 op-roll op-add op-mul op-mul op-dup op-over op-mul op-2
    op-pick op-dup op-add op-sub op-rot op-over op-sub op-rot op-mul op-2 op-pick op-3 op-roll
    op-mul op-dup op-add op-sub op-depth op-1sub op-pick op-mod
    op-swap op-3 op-roll op-mul op-depth op-1sub op-pick op-mod
    op-swap op-rot
    op-endif
;

: r1-add-points ( script -- script )
    ( Cached p and 3b are at the bottom of the stack. The top six items are the input points. )
    op-over op-5 op-pick op-mul op-over op-5 op-pick op-mul -3 bsv-num op-over op-mul op-8
    op-pick op-6 op-pick op-mul op-over op-over op-3 op-mul op-add op-9 op-pick op-9 op-pick
    op-add op-7 op-pick op-7 op-pick op-add op-mul op-5 op-pick op-sub op-4 op-pick op-sub op-11
    op-pick op-11 op-roll op-add op-9 op-pick op-9 op-roll op-add op-mul op-3 op-pick op-sub
    op-6 op-pick op-sub op-10 op-roll op-10 op-roll op-add op-9 op-roll op-9 op-roll op-add
    op-mul op-4 op-pick op-sub op-6 op-pick op-sub -3 bsv-num op-over op-mul op-depth op-2
    op-sub op-pick op-8 op-roll op-mul op-add op-7 op-pick op-over op-add op-8 op-roll op-rot
    op-sub op-rot op-depth op-2 op-sub op-pick op-mul op-3 op-7 op-roll op-8 op-roll op-sub
    op-mul op-sub op-over op-4 op-pick op-mul op-over op-6 op-pick op-mul op-sub op-depth
    op-1sub op-pick op-mod
    op-rot op-3 op-pick op-mul op-rot op-6 op-pick op-mul op-add op-depth op-1sub op-pick op-mod
    op-rot op-4 op-roll op-mul op-3 op-roll op-4 op-roll op-mul op-add op-depth op-1sub op-pick
    op-mod
;

: r1-digits-split4 ( script -- script )
    ( u digit [G]; pop after the Q digit )
    op-over 16 bsv-num op-mod op-toaltstack
    ( v digit [Q] )
    op-dup 16 bsv-num op-mod op-toaltstack
    16 bsv-num op-div op-swap 16 bsv-num op-div op-swap
;

: r1-add-selected ( script -- script )
    op-swap op-sub
    op-dup op-toaltstack op-pick op-fromaltstack
    op-dup op-toaltstack op-pick op-fromaltstack op-pick r1-add-points
;

: r1-step-split4-with ( script cell -- script )
    bsv-empty swap r1-double-point-with 4 bsv-repeat-code bsv-cat-code
    ( near table: Q )
    op-fromaltstack 3 bsv-num op-mul 50 bsv-num r1-add-selected
    ( far table: G )
    op-fromaltstack 3 bsv-num op-mul 98 bsv-num r1-add-selected
;

: r1-normalize-endpoint ( script -- script )
    ( Normalize X and Z before the ECDSA x-coordinate comparison. )
    op-depth op-1sub op-pick op-tuck op-mod op-over op-add op-swap op-mod op-swap op-toaltstack
    op-swap op-depth op-1sub op-pick op-tuck op-mod op-over op-add op-swap op-mod op-swap
    op-fromaltstack op-swap
;

: r1-copy-r-low ( script -- script )
    100 bsv-num op-pick
;

: r1-copy-r-high ( script -- script )
    99 bsv-num op-pick
;

: r1-drop-two ( script -- script )
    op-2drop
;

: r1-clear-points ( script -- script )
    bsv-empty r1-drop-two 51 bsv-repeat-code bsv-cat-code
;
