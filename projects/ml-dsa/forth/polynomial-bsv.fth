REQUIRE ntt-bsv-output.fth

( Represent each polynomial as a positive ScriptNum with 64-bit digits.
  The key digits are at most 24 bits. Adding q to each input coefficient
  keeps it positive and below 2^24, and preserves its residue modulo q.
  At most eight products contribute at most 256 terms per digit each,
  giving a digit bound below 2^59 throughout the linear convolution. )

: polynomial-bsv-lane-width ( -- cell ) 8 ;
: polynomial-bsv-polynomial-size ( -- cell ) ntt-degree polynomial-bsv-lane-width * ;
: polynomial-bsv-key-size ( -- cell ) ntt-degree 3 * ;
: polynomial-bsv-t1-size ( -- cell ) ntt-degree 10 * 8 / ;

: polynomial-bsv-lane-number ( script cell -- script ) { code value -- }
    code value polynomial-bsv-lane-width cell>le-bytes bsv-push
    ntt-degree bsv-tile-top op-bin2num ;

( Replace c || z with one ScriptNum per input polynomial. The response
  decoder complements its wire digits, producing gamma1 + z - 1.
  Split the wide byte vector before parsing any of its polynomials as
  numbers. The challenge decoder produces c + 1. The challenge is on top
  at exit, followed by the responses in column order below it. )
: polynomial-bsv-inputs-with-sign ( script cell cell cell cell -- script )
    { code columns bits gamma1 negate-challenge | width -- }
    polynomial-bsv-lane-width to width
    code op-size ntt-degree columns ntt-degree * bits * 8 / + bsv-num op-numequalverify
    ntt-degree bsv-num op-split op-swap op-toaltstack
    columns bits width ntt-expand-wire-response
    ntt-modulus gamma1 - 1+ polynomial-bsv-lane-number op-swap
    bsv-empty polynomial-bsv-polynomial-size bsv-num op-split op-swap
    op-bin2num op-2 op-pick op-add op-toaltstack columns 1- ntt-packing-repeat
    op-bin2num op-add op-toaltstack
    bsv-empty op-fromaltstack columns 1+ ntt-packing-repeat
    width ntt-widen-challenge op-bin2num
    negate-challenge if
        ntt-modulus 1+ polynomial-bsv-lane-number op-swap op-sub
    else
        ntt-modulus 1- polynomial-bsv-lane-number op-add
    then ;

: polynomial-bsv-inputs ( script cell cell cell -- script )
    0 polynomial-bsv-inputs-with-sign ;

( Keep one mask per split level below the input polynomials. The topmost
  mask is for half-size 128 and the bottom one is for half-size 1. )
: polynomial-bsv-key-bank ( script -- script ) { code | half -- }
    code
    8 0 do
        1 i lshift to half
        half polynomial-bsv-lane-width * half 3 * ntt-output-low-mask
        ntt-degree half / bsv-tile-top
    loop ;

( Each pair of half-runs occupies the first 6*h bytes of a 16*h
  byte block. Shift a copy 5*h bytes later. The mask keeps the
  original lower run at offset zero and the shifted upper run at 8*h.
  The inputs, accumulator, copied factor and key are above the bank. )
: polynomial-bsv-expand-key ( script cell -- script ) { code inputs -- }
    code polynomial-bsv-polynomial-size polynomial-bsv-key-size - ntt-packing-zeroes op-cat
    8 0 do
        op-dup 128 i rshift 40 * bsv-num op-rshift op-or
        inputs i + 3 + bsv-num op-pick op-and
    loop
    op-bin2num ;

: polynomial-bsv-key-operand ( script bytes cell -- script ) { code coefficients index -- }
    code coefficients OP_SIZE nip 0= if
        op-reserved
    else
        coefficients index polynomial-bsv-key-size * polynomial-bsv-key-size bytes-slice bsv-push
    then ;

( Split the 512 digits into the low and high halves L and H. X^256
  equals -1, so the result is L - H. Add a multiple of q at least 2^59
  to every lane before subtracting. No lane borrows from its neighbor
  and each resulting lane is below 2^61. The largest arithmetic item
  is the 4096-byte linear convolution. )
: polynomial-bsv-fold ( script -- script ) { code | bias -- }
    1 59 lshift ntt-modulus 1- + ntt-modulus / ntt-modulus * to bias
    code polynomial-bsv-polynomial-size 2 * bsv-num op-num2bin
    polynomial-bsv-polynomial-size bsv-num op-split op-bin2num op-swap op-bin2num
    bias polynomial-bsv-lane-number op-add op-swap op-sub
    polynomial-bsv-polynomial-size bsv-num op-num2bin ;

: polynomial-bsv-reciprocal ( -- bytes )
    { | remainder dividend -- }
    ( Divide the base-256 digits of 2^88 and round up the last digit. )
    1 to remainder
    bytes-empty
    11 0 do
        remainder 256 * to dividend
        dividend ntt-modulus mod to remainder
        dividend ntt-modulus / i 10 = remainder 0<> and if 1+ then
        cell>byte bytes-cat
    loop ;

( Reduce a row of positive digits together. A rounded-up reciprocal
  at 88 bits gives the exact quotient since x*q is below 2^84. Splitting
  even and odd digits leaves 128 bits per product. Each product is below
  2^127 since q exceeds 2^22. After the 11-byte shift only the low five
  bytes of each lane come from its own product. )
: polynomial-bsv-reduce ( script -- script )
    { code | width fixed:script quotient:script -- }
    polynomial-bsv-lane-width to width
    bsv-empty polynomial-bsv-polynomial-size bsv-num op-num2bin to fixed
    code width 2 * width ntt-output-low-mask ntt-degree 2 / bsv-tile-top
    polynomial-bsv-reciprocal bsv-num-be op-3dup op-drop op-and
    op-dup op-4 op-pick op-xor
    bsv-empty op-bin2num op-2 op-pick op-mul fixed bsv-cat-code
    88 bsv-num op-lshift op-3 op-pick op-and to quotient
    width 8 * bsv-num op-lshift quotient bsv-cat-code
    width 8 * bsv-num op-rshift op-swap quotient bsv-cat-code
    op-or width 5 ntt-output-low-mask ntt-degree bsv-tile-top op-and
    op-bin2num ntt-modulus bsv-num op-mul
    op-nip op-nip op-swap op-bin2num op-swap op-sub fixed bsv-cat-code ;

( Join the low three bytes of each lane in coefficient order. The low
  bytes of both halves become contiguous at each level of the merge. )
: polynomial-bsv-collapse ( script -- script ) { code | width half -- }
    polynomial-bsv-lane-width to width
    code
    8 0 do
        1 i lshift to half
        op-dup width 3 - half * 8 * bsv-num op-lshift op-or
        width 2 * half * 6 half * ntt-output-low-mask
        ntt-degree 2 half * / bsv-tile-top op-and
    loop
    polynomial-bsv-key-size bsv-num op-split op-drop ;

: polynomial-bsv-row ( script bytes cell cell script script -- script )
    { code coefficients row inputs expand-key finish -- }
    code op-0
    inputs 0 do
        i 1+ bsv-num op-pick
        coefficients row inputs * i + polynomial-bsv-key-operand
        expand-key bsv-cat-code op-mul op-add
    loop
    finish bsv-cat-code op-toaltstack ;

: polynomial-bsv-collect-rows ( script cell cell -- script )
    { code inputs rows -- }
    code bsv-empty op-2drop inputs 2 / ntt-packing-repeat
    bsv-empty op-drop inputs 2 mod ntt-packing-repeat
    bsv-empty op-2drop 4 ntt-packing-repeat
    op-fromaltstack
    bsv-empty op-fromaltstack op-swap op-cat rows 1- ntt-packing-repeat ;

: polynomial-bsv-check-shape ( cell cell cell cell -- )
    { rows columns bits gamma1 -- }
    rows 0> rows 8 <= and columns 0> columns 7 <= and and OP_VERIFY
    bits 18 = bits 20 = or OP_VERIFY
    gamma1 1 bits 1- lshift = OP_VERIFY ;

( Compile-time operands are canonical residues, three little-endian
  bytes each, ordered by row then polynomial. The challenge polynomial
  comes first in each row. Empty data emits one relocation per polynomial.
  The Script consumes c || z and returns the rows in coefficient order. )
: ml-dsa-verify-polynomial-equation ( script bytes cell cell cell cell -- script )
    { code coefficients rows columns bits gamma1 | inputs key-size expand-key:script finish:script -- }
    rows columns bits gamma1 polynomial-bsv-check-shape
    columns 1+ to inputs
    coefficients OP_SIZE nip to key-size
    key-size 0= key-size rows inputs * polynomial-bsv-key-size * = or OP_VERIFY
    bsv-empty inputs polynomial-bsv-expand-key to expand-key
    bsv-empty polynomial-bsv-fold polynomial-bsv-reduce polynomial-bsv-collapse to finish
    code op-toaltstack polynomial-bsv-key-bank op-fromaltstack
    columns bits gamma1 polynomial-bsv-inputs
    rows 0 do
        coefficients i inputs expand-key finish polynomial-bsv-row
    loop
    inputs rows polynomial-bsv-collect-rows ;

( Spread raw public-key t1 rows as bytes before reading any ScriptNum.
  At most eight 2048-byte rows are live in this vector. )
: polynomial-bsv-spread-t1 ( script cell -- script ) { code rows -- }
    code op-size rows polynomial-bsv-t1-size * bsv-num op-numequalverify
    rows 10 polynomial-bsv-lane-width ntt-spread-wire-polynomials ;

( The remaining t1 rows sit above the response and challenge factors.
  Take the next row and start the accumulator with its challenge product.
  Response column zero is three items below the top during each pick. )
: polynomial-bsv-t1-row ( script bytes cell cell script script -- script )
    { code coefficients row columns expand-key finish -- }
    code polynomial-bsv-polynomial-size bsv-num op-split op-swap op-bin2num
    op-2 op-pick op-mul
    columns 0 do
        i 3 + bsv-num op-pick
        coefficients row columns * i + polynomial-bsv-key-operand
        expand-key bsv-cat-code op-mul op-add
    loop
    finish bsv-cat-code op-toaltstack ;

( Only the A polynomials are linked in this layout. t1 contains 10-bit
  public-key digits. Scale the packed q-c factor by 8192 once and reuse
  it across rows. Its digits remain below 2^36, so multiplying by t1
  adds less than 2^46 per coefficient product. The existing convolution
  and residue bounds still apply. Runtime stack: c || z, t1 -> rows. )
: ml-dsa-verify-polynomial-t1-equation ( script bytes cell cell cell cell -- script )
    { code coefficients rows columns bits gamma1 | inputs key-size expand-key:script finish:script -- }
    rows columns bits gamma1 polynomial-bsv-check-shape
    columns 1+ to inputs
    coefficients OP_SIZE nip to key-size
    key-size 0= key-size rows columns * polynomial-bsv-key-size * = or OP_VERIFY
    bsv-empty inputs 1+ polynomial-bsv-expand-key to expand-key
    bsv-empty polynomial-bsv-fold polynomial-bsv-reduce polynomial-bsv-collapse to finish
    code rows polynomial-bsv-spread-t1 op-toaltstack
    op-toaltstack polynomial-bsv-key-bank op-fromaltstack
    columns bits gamma1 -1 polynomial-bsv-inputs-with-sign
    8192 bsv-num op-mul op-fromaltstack
    rows 0 do
        coefficients i columns expand-key finish polynomial-bsv-t1-row
    loop
    op-drop inputs rows polynomial-bsv-collect-rows ;
