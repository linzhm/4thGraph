REQUIRE BSV

: ntt-packing-repeat ( script script cell -- script )
    bsv-repeat-code bsv-cat-code ;

: ntt-packing-zeroes ( script cell -- script )
    swap op-0 swap bsv-num op-num2bin ;

: ntt-packing-ones ( script cell -- script )
    swap bytes-hex ff bsv-push swap bsv-tile-top ;

: ntt-emit-packed-bias ( script bytes cell -- script )
    ( The input is one big-endian lane padded to its fixed width. )
    bytes-repeat bsv-num-be ;

: ntt-packing-shorter ( script script -- script ) { literal tiled -- }
    ( On ties retain the direct literal. )
    tiled script-size literal script-size < if tiled else literal then ;

: ntt-packing-mask-byte ( cell cell -- cell ) { index half-bits -- }
    ( The mask selects half-bits bits starting at bit half-bits. )
    1 half-bits 2 * index 8 * - 0 max 8 min lshift
    1 half-bits index 8 * - 0 max 8 min lshift - ;

: ntt-packing-mask-literal ( cell cell -- script ) { half-bits block-bytes -- }
    bsv-empty bytes-empty
    block-bytes 0 ?do
        i half-bits ntt-packing-mask-byte cell>byte bytes-cat
    loop
    bsv-push ;

: ntt-packing-mask ( cell cell -- script ) { half-bits block-bytes | width -- }
    half-bits block-bytes ntt-packing-mask-literal
    half-bits 8 mod 0= if
        half-bits 8 / to width
        bsv-empty width ntt-packing-zeroes width ntt-packing-ones op-cat
        block-bytes width 2 * - ntt-packing-zeroes op-cat
        ntt-packing-shorter
    then ;

: ntt-packing-factor ( cell -- script ) { shift -- }
    ( The factor 2^shift - 1 replaces the selected bits with shifted ones. )
    bsv-empty
    1 shift 8 mod lshift 1- cell>byte
    bytes-hex ff shift 8 / bytes-repeat bytes-cat bsv-num-be
    shift 8 mod 0= if
        bsv-empty shift 8 / ntt-packing-ones
        bytes-hex 00 bsv-push op-cat op-bin2num
        ntt-packing-shorter
    then ;

: ntt-packing-spread-stage ( script cell cell cell -- script ) { code columns bits half -- }
    ( The high half of every padded block moves past the lower half's gap. )
    code op-dup
    bits half * half 6 * ntt-packing-mask
    256 columns * half 2 * / bsv-tile-top
    bsv-cat-code op-and op-bin2num
    24 bits - half * ntt-packing-factor bsv-cat-code
    op-mul op-swap op-bin2num op-add
    768 columns * bsv-num op-num2bin ;

: ntt-expand-wire-response ( script cell cell -- script ) { code columns bits | wire padding -- }
    ( Complement the dense wire digits and spread them into three-byte slots. )
    32 bits * to wire
    768 wire - to padding
    code op-invert
    bsv-empty wire bsv-num op-split op-swap
    padding ntt-packing-zeroes op-cat op-toaltstack
    columns 1- ntt-packing-repeat
    padding ntt-packing-zeroes op-cat
    bsv-empty op-fromaltstack op-swap op-cat columns 1- ntt-packing-repeat
    8 0 do
        columns bits 128 i rshift ntt-packing-spread-stage
    loop ;

: ntt-packing-response-bias ( cell cell -- bytes ) { value width -- }
    bytes-hex 00 width 3 - bytes-repeat
    value 65536 / cell>byte bytes-cat
    value 256 / 256 mod cell>byte bytes-cat
    value 256 mod cell>byte bytes-cat ;

: ntt-packing-coefficient ( script cell -- script ) { code inputs -- }
    ( Read the challenge byte and one expanded coefficient per response. )
    code inputs 1- bsv-num op-roll op-1 op-split op-swap op-bin2num
    bsv-empty inputs bsv-num op-roll op-3 op-split op-swap op-rot
    inputs 4 + bsv-num op-pick op-mul op-add
    inputs 1- ntt-packing-repeat
    inputs 1+ bsv-num op-pick op-sub op-toaltstack ;

: ntt-packing-drop-tails ( script cell -- script ) { code count -- }
    code bsv-empty op-2drop count 2 / ntt-packing-repeat
    bsv-empty op-drop count 2 mod ntt-packing-repeat ;

: ntt-pack-expanded-response ( script cell cell cell cell -- script )
    { code columns bits gamma1 width | marker -- }
    ( For the 18-bit and 20-bit wire digits, the marker above the digit
      sets a nonzero, sign-clear high byte. The resulting three bytes
      are a minimal positive ScriptNum. Subtract gamma1 - 1 plus the
      marker from each packed response lane to recover z. )
    1 bits 16 max lshift to marker
    code op-toaltstack gamma1 1- marker + width ntt-packing-response-bias columns ntt-emit-packed-bias
    op-fromaltstack 256 bsv-num op-split columns bits ntt-expand-wire-response
    marker 3 cell>le-bytes bsv-push 256 columns * bsv-tile-top op-or
    bsv-empty 768 bsv-num op-split columns 1- ntt-packing-repeat
    bsv-empty columns 1+ ntt-packing-coefficient 256 ntt-packing-repeat
    columns 2 + ntt-packing-drop-tails ;
