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

: ntt-packing-spread-stage ( script cell cell cell cell -- script )
    { code columns bits half width | shift tail -- }
    ( Move the selected upper half later in the little-endian vector. )
    code op-dup
    bits half * half width 2 * * ntt-packing-mask
    256 columns * half 2 * / bsv-tile-top
    bsv-cat-code op-and op-tuck op-xor op-swap
    width 8 * bits - half * to shift
    shift 8 mod to tail
    tail if
        ( Script shifts bytes in big-endian order. For a residual LE left
          shift, take the high bits from the left shift and the low bits
          from the preceding byte using a right shift of 16 minus tail.
          The vector stays bytes through every spread pass. )
        op-dup tail bsv-num op-lshift op-swap 16 tail - bsv-num op-rshift
        op-over op-xor 1 tail lshift 1- bsv-num width 256 * columns * bsv-tile-top
        op-and op-xor
    then
    shift 8 / 8 * bsv-num op-rshift op-xor ;

: ntt-spread-wire-polynomials ( script cell cell cell -- script )
    { code columns bits width | wire padding -- }
    ( Spread the dense wire digits into fixed-width lanes. )
    32 bits * to wire
    width 256 * wire - to padding
    code
    bsv-empty wire bsv-num op-split op-swap
    padding ntt-packing-zeroes op-cat op-toaltstack
    columns 1- ntt-packing-repeat
    padding ntt-packing-zeroes op-cat
    bsv-empty op-fromaltstack op-swap op-cat columns 1- ntt-packing-repeat
    8 0 do
        columns bits 128 i rshift width ntt-packing-spread-stage
    loop ;

: ntt-expand-wire-response ( script cell cell cell -- script )
    { code columns bits width -- }
    code op-invert columns bits width ntt-spread-wire-polynomials ;

: ntt-packing-response-bias ( cell cell -- bytes ) { value width -- }
    bytes-hex 00 width 3 - bytes-repeat
    value 65536 / cell>byte bytes-cat
    value 256 / 256 mod cell>byte bytes-cat
    value 256 mod cell>byte bytes-cat ;
( Exchange two bits of the lane index. The mask selects the lanes that
  have the lower bit set and the upper bit clear. )
: ntt-transpose-mask ( script cell cell cell cell -- script )
    { code low high width index-bits | half -- }
    1 low lshift width * to half
    code half ntt-packing-zeroes half ntt-packing-ones op-cat
    1 high low - 1- lshift bsv-tile-top
    1 high lshift width * ntt-packing-zeroes op-cat
    1 index-bits high - 1- lshift bsv-tile-top ;

: ntt-transpose-step ( script cell cell cell cell -- script )
    { code low high width index-bits | distance -- }
    1 high lshift 1 low lshift - width * 8 * to distance
    code op-dup op-dup distance bsv-num op-lshift op-xor
    low high width index-bits ntt-transpose-mask op-and
    op-dup distance bsv-num op-rshift op-or op-xor ;

: ntt-transpose-response ( script cell -- script ) { code width -- }
    ( Swap the eight coefficient-index bits with the three column-index
      bits to group all eight input lanes of a coefficient together. )
    code
    0 8 width 11 ntt-transpose-step
    1 9 width 11 ntt-transpose-step
    2 10 width 11 ntt-transpose-step
    3 8 width 11 ntt-transpose-step
    4 9 width 11 ntt-transpose-step
    5 10 width 11 ntt-transpose-step
    6 8 width 11 ntt-transpose-step
    7 9 width 11 ntt-transpose-step
    8 10 width 11 ntt-transpose-step
    9 10 width 11 ntt-transpose-step ;

: ntt-widen-challenge ( script cell -- script ) { code width -- }
    ( Add one to each signed challenge digit with no carry or borrow. )
    code op-dup
    bytes-hex 80 bsv-push 256 bsv-tile-top op-and
    op-6 op-rshift op-bin2num op-toaltstack
    op-1 256 bsv-tile-top op-tuck op-and
    op-bin2num op-swap op-bin2num op-add op-fromaltstack op-sub
    256 bsv-num op-num2bin
    width 1- 256 * ntt-packing-zeroes op-cat
    8 0 do
        1 8 128 i rshift width ntt-packing-spread-stage
    loop ;

: ntt-pack-expanded-response ( script cell cell cell cell -- script )
    { code columns bits gamma1 width -- }
    ( The subtractions recover signed z and c from complemented wire
      digits and from c+1. Padding brings every profile to eight lanes
      for transposition. The extracted padding remains zero. )
    code op-toaltstack
    bytes-hex 01 gamma1 1- width ntt-packing-response-bias columns bytes-repeat bytes-cat
    bsv-num-be
    op-fromaltstack 256 bsv-num op-split op-swap op-toaltstack
    columns bits width ntt-expand-wire-response
    ( Reverse the response columns and place the challenge last. )
    bsv-empty width 256 * bsv-num op-split op-swap op-toaltstack
    columns 1- ntt-packing-repeat
    bsv-empty op-fromaltstack op-cat columns 1- ntt-packing-repeat
    op-fromaltstack width ntt-widen-challenge op-cat
    columns 7 < if 7 columns - width 256 * * ntt-packing-zeroes op-cat then
    width ntt-transpose-response
    bsv-empty width 8 * bsv-num op-split op-swap op-bin2num
    op-2 op-pick op-sub op-toaltstack 256 ntt-packing-repeat
    op-2drop ;
