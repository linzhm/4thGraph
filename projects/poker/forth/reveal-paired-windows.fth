REQUIRE reveal-indexed-multiply.fth
REQUIRE proof-repetition.fth

: reveal-copy-triple ( script cell -- script ) { code depth }
    code depth script-pick-depth depth script-pick-depth depth script-pick-depth ;

: reveal-paired-row ( script cell -- script ) { code row }
    ( Append i*A+B, i*A+2*B and i*A+3*B after entry i*A. )
    code 3 0 do
        i 3 * 2 + reveal-copy-triple row 3 * 2 + reveal-copy-triple
        0 secp256k1-scaled-add-with-field
    loop ;

: reveal-paired-table ( script -- script )
    ( Keep s and t below the fifteen projective triples in joint digit order. )
    op-toaltstack op-toaltstack secp256k1-scale-affine-pair op-fromaltstack op-fromaltstack
    op-2rot op-2rot
    ( B, 2*B, 3*B. )
    op-2dup op-1 op-3dup 0 secp256k1-scaled-double-with-field
    op-3dup 10 script-pick-depth 10 script-pick-depth 0 secp256k1-scaled-add-affine-with-field
    ( Rows beginning at A, 2*A and 3*A. )
    12 script-pick-depth 12 script-pick-depth op-1 4 reveal-paired-row
    11 reveal-copy-triple 0 secp256k1-scaled-double-with-field 8 reveal-paired-row
    11 reveal-copy-triple 26 reveal-copy-triple 0 secp256k1-scaled-add-with-field 12 reveal-paired-row
    4 0 do 48 i - bsv-num op-roll op-drop loop ;

: reveal-paired-step ( script -- script )
    ( Advance two bits at once. Both scalars select their digits at the same mask. )
    ( Each digit reads past 45 table coordinates, the field and the accumulator. )
    1 secp256k1-scaled-double-pair-with-field
    op-fromaltstack op-dup op-4 op-div op-toaltstack
    51 script-pick-depth op-over op-div op-4 op-mod op-4 op-mul
    51 script-pick-depth op-rot op-div op-4 op-mod op-add
    op-ifdup op-if
        ( With the digit retained, entry d starts at depth 52-3*d. )
        52 reveal-indexed-point-at 1 secp256k1-scaled-add-with-field
    op-endif ;

: reveal-joint-paired ( script -- script )
    reveal-paired-table op-depth op-1sub op-pick
    bytes-hex 4000000000000000000000000000000000000000000000000000000000000000 bsv-num-be op-toaltstack
    op-0 op-1 op-0 bsv-empty reveal-paired-step bsv-compact-stack poker-proof-repetitions script-append-repeated
    24 reveal-indexed-finish ;
