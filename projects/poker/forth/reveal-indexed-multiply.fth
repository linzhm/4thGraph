REQUIRE stdlib/secp256k1.fth

: reveal-indexed-table ( script -- script )
    ( Scale A and B to 3*b = 1. Store s, t, then projective triples B, A and A+B. )
    op-toaltstack op-toaltstack secp256k1-scale-affine-pair op-fromaltstack op-fromaltstack
    op-5 op-pick op-5 op-pick op-1
    op-6 op-pick op-6 op-pick 0 secp256k1-scaled-add-affine-with-field
    bsv-empty op-toaltstack 3 script-append-repeated
    op-2rot op-2rot op-2swap op-1 op-rot op-rot op-1
    3 script-restore-items ;

: reveal-indexed-point-at ( script cell -- script ) { code base }
    ( The X depth is base minus three times the digit while we retain the index. )
    ( Picking X raises all remaining depths by one, so Y uses the same index. )
    code op-3 op-mul base bsv-num op-swap op-sub
    op-dup op-pick op-over op-pick op-2 op-roll op-1sub op-pick ;

: reveal-indexed-point ( script -- script ) 16 reveal-indexed-point-at ;

: reveal-indexed-bit ( script -- script )
    ( s t [B A A+B] p X Y Z, with the current bit mask on altstack. )
    ( The local p makes reductions use a fixed stack depth. )
    1 secp256k1-scaled-double-with-field
    op-fromaltstack op-dup op-2 op-div op-toaltstack
    15 script-pick-depth op-over op-div op-2 op-mod op-2 op-mul
    15 script-pick-depth op-rot op-div op-2 op-mod op-add
    op-dup op-if
        reveal-indexed-point 1 secp256k1-scaled-add-with-field
    op-else op-drop op-endif ;

: reveal-indexed-finish ( script cell -- script )
    swap op-fromaltstack op-drop
    bsv-empty op-toaltstack 3 script-append-repeated swap
    script-drop-pairs 3 script-restore-items
    ( Map back to the original curve with u^-2 and u^-3 before equality checks. )
    op-rot bytes-hex 51e98ee0a1e932bb01f5d59c7bf867f0f4fba1532fd64ac1ac8f1dbab09dc55b bsv-num-be op-mul secp256k1-reduce
    op-rot bytes-hex acb3cab5438d21efe0645b332f4e013a5d24fbecbe7e0cbbfdbb4a9354d3c47a bsv-num-be op-mul secp256k1-reduce op-rot ;

: reveal-joint-indexed ( script -- script )
    reveal-indexed-table
    op-depth op-1sub op-pick
    bytes-hex 8000000000000000000000000000000000000000000000000000000000000000 bsv-num-be op-toaltstack
    op-0 op-1 op-0 bsv-empty reveal-indexed-bit bsv-compact-stack 256 script-append-repeated
    6 reveal-indexed-finish ;
