REQUIRE ntt-bsv-transform.fth
REQUIRE ntt-bsv-packing.fth

( For each transform, add its magnitude bound to the smallest positive
  integer with a nonzero high byte, then round up to a multiple of q.
  The compiler checks the offset for the declared bound. Every resulting
  lane has a nonzero, sign-clear high byte and preserves the residue. )
: ntt-forward-bound ( -- bytes )
    bytes-hex 11362e4325b2c77f81b2f2c3e42bfa7bd13652481748000000 ;

: ntt-inverse-bound ( -- bytes )
    bytes-hex 025bbc3edc4c0cdc02541c5a4a4a9e0bd63fa637404ab5530000 ;

: ntt-forward-bias-lane ( -- bytes )
    ntt-forward-bound ntt-modulus ntt-forward-width bsv-positive-lane-bias ;

: ntt-inverse-bias-lane ( -- bytes )
    ntt-inverse-bound ntt-modulus ntt-inverse-width bsv-positive-lane-bias ;

: ntt-read-lane ( script cell -- script )
    bsv-num op-split op-swap ;

: ntt-dot-product ( script bytes cell cell cell -- script )
    { code coefficients offset inputs last-row | slot-mode -- }
    coefficients OP_SIZE nip 0= to slot-mode
    code last-row 0= if op-3dup then
    inputs 0 do
        i if
            last-row i 3 < or if op-swap else i 1+ bsv-num op-pick then
        then
        slot-mode if op-reserved else
            coefficients offset i + 3 * 3 bytes-slice bytes>u64-le bsv-num
        then
        op-mul
        i if op-add then
    loop ;

( q sits below the input lanes throughout the dot products. The last row
  consumes those inputs. Store one packed coefficient for the inverse
  transform with row zero in the low lane. The first result is the high
  lane and can keep its minimal encoding. Normalize the joined lanes
  because a zero high lane exposes the padding of the next lane. )
: ntt-pointwise ( script bytes cell cell cell -- script )
    { code coefficients index rows inputs | offset last-row -- }
    code
    bsv-empty ntt-forward-width bsv-num op-split inputs 1- bsv-repeat-code bsv-cat-code
    rows 0 do
        i rows 1- = to last-row
        index rows * i + inputs * to offset
        coefficients offset inputs last-row ntt-dot-product
        last-row if op-over else inputs 1+ bsv-num op-pick then
        op-mod i if ntt-inverse-width bsv-num op-num2bin then
        op-toaltstack
    loop
    op-fromaltstack
    bsv-empty op-fromaltstack op-cat rows 1- bsv-repeat-code bsv-cat-code
    op-bin2num op-toaltstack ;

: ntt-write-rows ( script bytes cell -- script )
    { code order rows | tail:script last:script -- }
    bsv-empty ntt-inverse-width ntt-read-lane rows 2 + bsv-num op-pick op-mod op-3 op-num2bin
    rows 1+ bsv-num op-roll op-cat op-swap
    rows 1- bsv-repeat-code to tail
    bsv-empty rows 1+ bsv-num op-pick op-mod op-3 op-num2bin
    rows bsv-num op-roll op-cat to last
    code ntt-degree bsv-num op-roll ntt-modulus bsv-num
    bsv-empty op-0 rows bsv-repeat-code bsv-cat-code
    ( Start at the last coefficient and prepend each digit in wire order. )
    order ntt-degree 0 do
        ntt-degree 1- i - rows 2 + ntt-take
        swap rows 2 + bsv-num op-pick op-add
        ntt-inverse-width rows * bsv-num op-num2bin tail bsv-cat-code last bsv-cat-code
        swap
    loop
    drop bsv-empty op-cat rows 1- bsv-repeat-code bsv-cat-code op-nip op-nip ;

( A one-byte signed challenge is followed by a checked packed response.
  The key coefficients arrive as three-byte little-endian residues in
  coefficient-major order with the rows reversed. Empty bytes reserve
  public-key relocation slots for the precompiled template. )
: ml-dsa-verify-equation ( script bytes cell cell cell cell -- script )
    { code coefficients rows columns bits gamma1 | restore:script inputs -- }
    columns 1+ to inputs
    bsv-empty op-fromaltstack ntt-degree bsv-repeat-code to restore
    code op-size columns bits * ntt-degree * 8 / ntt-degree + bsv-num op-numequalverify
    op-toaltstack
    bytes-hex 01 bytes-hex 00 ntt-forward-width bytes-repeat bytes-cat bsv-num-be
    ntt-forward-bias-lane inputs ntt-emit-packed-bias op-fromaltstack
    columns bits gamma1 ntt-forward-width ntt-pack-expanded-response
    ( Add the packed bias once to the constant term before the transform. )
    op-nip restore bsv-cat-code ntt-degree bsv-num op-roll op-add
    0 ntt-paired-transform drop ntt-modulus bsv-num
    ntt-degree 0 do
        op-swap ntt-forward-width inputs * bsv-num op-num2bin
        coefficients i rows inputs ntt-pointwise
    loop
    op-drop ntt-inverse-bias-lane rows ntt-emit-packed-bias
    restore bsv-cat-code -1 ntt-paired-transform rows ntt-write-rows ;
