REQUIRE ntt-bsv-transform.fth
REQUIRE ntt-bsv-packing.fth

( For each transform, add its magnitude bound to the smallest positive
  integer with a nonzero high byte, then round up to a multiple of q.
  The compiler checks the offset for the declared bound. Every resulting
  lane has a nonzero, sign-clear high byte and preserves the residue. )
: ntt-forward-bound ( -- bytes )
    bytes-hex 11362e4325b2c77f81b2f2c3e42bfa7bd13652481748000000 ;

( Pointwise products skip reduction. A row has at most eight products
  of a biased forward lane by a residue at most q-1. The inverse layers
  each grow the bound by at most q-1 because the twiddles are centered.
  The bound below is eight times the largest biased forward lane times
  q-1 raised to the ninth power. )
: ntt-inverse-bound ( -- bytes )
    bytes-hex 8c73e0ee026e7935b680697504ef2bc048004b8042b903515814d4c074206a1e1b75cc73000000000000000000000000000000 ;

: ntt-forward-bias-lane ( -- bytes )
    ntt-forward-bound ntt-modulus ntt-forward-width bsv-positive-lane-bias ;

: ntt-inverse-bias-lane ( -- bytes )
    ntt-inverse-bound ntt-modulus ntt-inverse-width bsv-positive-lane-bias ;

: ntt-read-lane ( script cell -- script )
    bsv-num op-split op-swap ;

( Replication shifts a dense column by W-3 bytes per copy, where W is
  the inverse lane width. Each copy occupies at most 24 bytes, so the
  shifted copies cannot intersect. The mask keeps row r from copy r:
  its three bytes start at r times W. Keep both constants above the
  unprocessed coefficients. )
: ntt-packed-column-constants ( script cell -- script ) { code rows | width -- }
    ntt-inverse-width to width
    code bytes-hex 01 bytes-hex 00 width 4 - bytes-repeat bytes-cat
    rows 1- bytes-repeat bytes-hex 01 bytes-cat bsv-num-be
    bytes-hex ffffff bytes-hex 00 width 3 - bytes-repeat bytes-cat
    rows bytes-repeat bsv-push ;

: ntt-dense-column ( script bytes cell cell cell cell -- script )
    { code coefficients index column rows inputs | width -- }
    rows 3 * to width
    code coefficients OP_SIZE nip 0= if op-reserved else
        coefficients index inputs * column + width * width bytes-slice bsv-num-be
    then ;

: ntt-packed-column ( script bytes cell cell cell cell -- script )
    { code coefficients index column rows inputs | depth -- }
    ( The packed sum, when present, adds one item above the constants.
      Multiply the selected residues by one forward lane, then accumulate
      all rows together. Every row stays below the packed lane radix. )
    inputs column - column 0> if 1+ then to depth
    code column if op-swap then
    coefficients index column rows inputs ntt-dense-column
    depth 2 + bsv-num op-pick op-mul
    ntt-inverse-width rows * bsv-num op-num2bin
    depth 1+ bsv-num op-pick op-and op-bin2num op-mul
    column if op-add then ;

: ntt-pointwise ( script bytes cell cell cell -- script )
    { code coefficients index rows inputs -- }
    code
    bsv-empty ntt-forward-width bsv-num op-split inputs 1- bsv-repeat-code bsv-cat-code
    inputs 0 do
        coefficients index i rows inputs ntt-packed-column
    loop
    op-toaltstack ;

: ntt-write-rows ( script bytes cell -- script )
    { code order rows | tail:script last:script -- }
    bsv-empty ntt-inverse-width ntt-read-lane rows 2 + bsv-num op-pick op-mod op-3 op-num2bin
    rows 1+ bsv-num op-roll op-cat op-swap
    rows 1- bsv-repeat-code to tail
    bsv-empty rows 1+ bsv-num op-pick op-mod op-3 op-num2bin
    rows bsv-num op-roll op-cat to last
    code ntt-degree bsv-num op-roll ntt-modulus bsv-num
    bsv-empty op-0 rows bsv-repeat-code bsv-cat-code
    ( Reduce only after the inverse transform. Start at the last
      coefficient and prepend each digit in wire order. )
    order ntt-degree 0 do
        ntt-degree 1- i - rows 2 + ntt-take
        swap rows 2 + bsv-num op-pick op-add
        ntt-inverse-width rows * bsv-num op-num2bin tail bsv-cat-code last bsv-cat-code
        swap
    loop
    drop bsv-empty op-cat rows 1- bsv-repeat-code bsv-cat-code op-nip op-nip ;

( A one-byte signed challenge is followed by a checked packed response.
  The build-time key data contains dense big-endian columns in coefficient
  order. Each column has three bytes per row, with row zero least
  significant. Empty bytes reserve one slot per column per coefficient. )
: ml-dsa-verify-equation ( script bytes cell cell cell cell -- script )
    { code coefficients rows columns bits gamma1 | restore:script inputs -- }
    columns 1+ to inputs
    bsv-empty op-fromaltstack ntt-degree bsv-repeat-code to restore
    code op-size columns bits * ntt-degree * 8 / ntt-degree + bsv-num op-numequalverify
    op-toaltstack
    ntt-forward-bias-lane inputs ntt-emit-packed-bias op-fromaltstack
    columns bits gamma1 ntt-forward-width ntt-pack-expanded-response
    ( Add the packed bias once to the constant term before the transform. )
    restore bsv-cat-code ntt-degree bsv-num op-roll op-add
    0 ntt-paired-transform drop rows ntt-packed-column-constants
    ntt-degree 0 do
        op-rot ntt-forward-width inputs * bsv-num op-num2bin
        coefficients i rows inputs ntt-pointwise
    loop
    op-2drop ntt-inverse-bias-lane rows ntt-emit-packed-bias
    restore bsv-cat-code -1 ntt-paired-transform rows ntt-write-rows ;
