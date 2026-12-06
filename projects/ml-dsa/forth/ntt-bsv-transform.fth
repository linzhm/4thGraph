REQUIRE BSV

( Shared constants for the ML-DSA ring and its packed Script lanes. )
: ntt-degree ( -- cell ) 256 ;
: ntt-modulus ( -- cell ) 8380417 ;
: ntt-forward-width ( -- cell ) 25 ;
: ntt-inverse-width ( -- cell ) 52 ;

( 1753 to the power of the eight-bit reversal of index, modulo q.
  The centered factors minimize the size of the emitted ScriptNums. )
: ntt-twiddle ( cell -- cell )
    { index | exponent factor result -- }
    8 0 do
        exponent 2 * index i rshift 1 and + to exponent
    loop
    1753 to factor
    1 to result
    8 0 do
        exponent i rshift 1 and if
            result factor * ntt-modulus mod to result
        then
        factor factor * ntt-modulus mod to factor
    loop
    result dup ntt-modulus 2 / > if ntt-modulus - then ;

( The build-time byte string represents the coefficient order on the Script stack,
  from the bottom to the top. Extracting a label emits its corresponding roll. )
: ntt-reversed-order ( -- bytes )
    { -- }
    bytes-empty
    ntt-degree 0 do ntt-degree 1- i - cell>byte bytes-cat loop ;

: ntt-roll ( script cell -- script )
    { code depth -- }
    code
    depth 0<> if
        depth 1 = if op-swap else
            depth 2 = if op-rot else depth bsv-num op-roll then
        then
    then ;

: ntt-take ( script bytes cell cell -- script bytes )
    { code order label above | position -- }
    order label bytes-find to position
    code order OP_SIZE nip 1- position - above + ntt-roll
    order position OP_SPLIT 1 OP_SPLIT nip bytes-cat ;

: ntt-butterfly ( script script cell cell -- script )
    { code twiddle inverse sum-first -- }
    code inverse 0= if twiddle bsv-cat-code op-mul then
    op-2dup
    sum-first if op-sub op-toaltstack op-add else op-add op-toaltstack op-sub then
    inverse if twiddle bsv-cat-code op-mul then
    op-fromaltstack ;

: ntt-pair-block ( cell cell cell cell cell cell cell -- script )
    { width inverse sort-tail first-right first-left second-left second-right
      | operand-a:script operand-b:script operand-c:script operand-d:script -- }
    width 1 > if
        ( Reuse a first-layer and a second-layer factor below the four values. )
        inverse if
            bsv-empty 3 bsv-num op-pick to operand-a
            bsv-empty first-left bsv-num to operand-b
            bsv-empty 4 bsv-num op-pick to operand-c
            operand-c op-negate to operand-d
        else
            bsv-empty 5 bsv-num op-pick dup to operand-a to operand-b
            bsv-empty 4 bsv-num op-pick to operand-c
            bsv-empty second-right bsv-num to operand-d
        then
    else
        bsv-empty first-right bsv-num to operand-a
        bsv-empty first-left bsv-num to operand-b
        inverse 0= operand-a script-size 3 > and if
            operand-a op-dup op-toaltstack to operand-a
            bsv-empty op-fromaltstack to operand-b
        then
        bsv-empty second-left bsv-num to operand-c
        bsv-empty second-right bsv-num to operand-d
    then
    bsv-empty operand-a inverse sort-tail ntt-butterfly op-2swap
    operand-b inverse sort-tail ntt-butterfly op-rot
    operand-c inverse 0 ntt-butterfly op-2swap
    inverse 0= if op-swap then
    operand-d inverse 0 ntt-butterfly
    width 1 > if op-2rot then ;

( Evaluate two layers on four related coefficients, before moving to the
  next group. The forward tail leaves the labels in reverse order so the
  dot products can consume them without additional rolls. )
: ntt-paired-group ( script bytes cell cell cell cell -- script bytes )
    { code order group groups width inverse
      | sort-tail first-width second-width first-right first-left second-left second-right
        start saved a b c d block:script -- }
    inverse 0= width 1 = and to sort-tail
    inverse if
        width to first-width
        width 2 * to second-width
        groups 4 * group 2 * - 1- ntt-twiddle negate to first-left
        groups 4 * group 2 * - 2 - ntt-twiddle negate to first-right
        groups 2 * group - 1- ntt-twiddle negate to second-left
        second-left negate to second-right
    else
        width 2 * to first-width
        width to second-width
        groups group + ntt-twiddle dup to first-left to first-right
        groups group + 2 * sort-tail if 1+ then ntt-twiddle to second-left
        groups group + 2 * sort-tail 0= if 1+ then ntt-twiddle to second-right
    then
    group width 4 * * to start
    width inverse sort-tail first-right first-left second-left second-right ntt-pair-block to block
    code width 1 > if
        inverse if second-left bsv-num first-right bsv-num
        else first-right bsv-num second-left bsv-num then
        2 to saved
    then
    order
    width 0 do
        start i + to a
        a first-width + to b
        a second-width + to c
        a width 3 * + to d
        a saved ntt-take b saved 1+ ntt-take
        c saved 2 + ntt-take d saved 3 + ntt-take
        swap block bsv-cat-code swap
        sort-tail if
            d cell>byte bytes-cat b cell>byte bytes-cat
            c cell>byte bytes-cat a cell>byte bytes-cat
        else
            c cell>byte bytes-cat a cell>byte bytes-cat
            d cell>byte bytes-cat b cell>byte bytes-cat
        then
    loop
    saved if swap op-2drop swap then ;

: ntt-paired-transform ( script cell -- script bytes )
    { code inverse | width groups group -- }
    code ntt-reversed-order
    inverse if 1 else 64 then to width
    4 0 do
        ntt-degree width 4 * / to groups
        groups 0 do
            inverse 0= width 1 = and if groups 1- i - else i then to group
            group groups width inverse ntt-paired-group
        loop
        inverse if width 4 * else width 4 / then to width
    loop ;
