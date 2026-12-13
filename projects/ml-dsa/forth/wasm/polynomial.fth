REQUIRE shake.fth

8380417 constant poly-q
256 constant poly-degree
1753 constant poly-root
8347681 constant poly-degree-inverse

create poly-zetas 2048 allot
create matrix-domain 2 allot
create matrix-block 168 allot

: poly-mod-q ( value -- residue )
    poly-q mod dup 0< if poly-q + then ;

: reverse-eight ( value -- reversed ) { value | result -- }
    0 to result
    8 0 do
        result 2 * value 1 and or to result
        value 1 rshift to value
    loop
    result ;

: prepare-poly-zetas ( -- )
    poly-zetas @ 0= if
        1
        poly-degree 0 do
            dup poly-zetas i reverse-eight cells + !
            poly-root * poly-mod-q
        loop
        drop
    then ;

( The arrays hold 256 cells and may initially contain signed coefficients.
  All butterfly outputs are canonical residues. )
: ntt ( poly -- ) { poly | width k offset zeta left right value term -- }
    prepare-poly-zetas
    128 to width
    0 to k
    8 0 do
        0 to offset
        begin offset poly-degree < while
            k 1+ to k
            poly-zetas k cells + @ to zeta
            offset width + offset do
                poly i cells + to left
                left width cells + to right
                left @ to value
                right @ zeta * to term
                value term - poly-mod-q right !
                value term + poly-mod-q left !
            loop
            offset width 2 * + to offset
        repeat
        width 1 rshift to width
    loop ;

: inverse-ntt ( poly -- ) { poly | width k offset zeta left right u v -- }
    prepare-poly-zetas
    1 to width
    poly-degree to k
    8 0 do
        0 to offset
        begin offset poly-degree < while
            k 1- to k
            poly-zetas k cells + @ negate to zeta
            offset width + offset do
                poly i cells + to left
                left width cells + to right
                left @ to u
                right @ to v
                u v + poly-mod-q left !
                u v - zeta * poly-mod-q right !
            loop
            offset width 2 * + to offset
        repeat
        width 2 * to width
    loop
    poly-degree 0 do
        poly i cells + dup @ poly-degree-inverse * poly-mod-q swap !
    loop ;

( Read only the bytes that contain this little-endian field. )
: unpack-digit ( addr index bits -- digit ) { addr index bits | offset shift cursor count value -- }
    index bits * to offset
    offset 7 and to shift
    addr offset 3 rshift + to cursor
    shift bits + 7 + 3 rshift to count
    0 to value
    count 0 ?do
        value cursor i + c@ i 8 * lshift or to value
    loop
    value shift rshift 1 bits lshift 1- and ;

( FIPS 204 RejNTTPoly absorbs rho followed by the column and row bytes.
  The sampled coefficients are already in NTT order. )
: add-matrix-product ( rho column row response output -- )
    { rho column row response output | count cursor addr sample dest -- }
    column matrix-domain c!
    row matrix-domain 1+ c!
    168 shake-begin
    rho 32 shake-absorb
    matrix-domain 2 shake-absorb
    shake-finish
    0 to count
    begin count poly-degree < while
        matrix-block 168 shake-squeeze
        0 to cursor
        begin cursor 168 < count poly-degree < and while
            matrix-block cursor + to addr
            addr c@ addr 1+ c@ 8 lshift or addr 2 + c@ 16 lshift or
            $7fffff and to sample
            sample poly-q < if
                output count cells + to dest
                dest @ response count cells + @ sample * + poly-mod-q dest !
                count 1+ to count
            then
            cursor 3 + to cursor
        repeat
    repeat ;

( Reconstruct this row of A*z - c*t1*2^13. The response and challenge
  inputs are already transformed. Only output is overwritten. )
: verify-row ( public-key response-ntt challenge-ntt row columns output -- )
    { public-key response-ntt challenge-ntt row columns output | t1 dest -- }
    public-key 32 + row 320 * + to t1
    poly-degree 0 do
        t1 i 10 unpack-digit 13 lshift output i cells + !
    loop
    output ntt
    poly-degree 0 do
        output i cells + to dest
        dest @ challenge-ntt i cells + @ * negate poly-mod-q dest !
    loop
    columns 0 ?do
        public-key i row response-ntt i poly-degree * cells + output add-matrix-product
    loop
    output inverse-ntt ;
