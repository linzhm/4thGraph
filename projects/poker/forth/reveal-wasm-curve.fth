\ secp256k1 arithmetic for public DLEQ witness construction.
\ Inputs and outputs use packed 32-byte little-endian coordinates.
\ A 64-byte all-zero point represents infinity. Entries require canonical
\ inputs unless documented otherwise. Scratch storage is private to one WASM
\ instance. These variable-time operations are for public scalars and points.

$ffffffff constant rw-limb-mask

\ A modulus context holds m, R^2 mod m, R mod m, m-2, and -m^-1 mod 2^32.
\ R is 2^256. The first 32 bytes are also useful to callers for range checks.
create rw-field
$fffffffefffffc2f , $ffffffffffffffff , $ffffffffffffffff , $ffffffffffffffff ,
$000007a2000e90a1 , $0000000000000001 , $0000000000000000 , $0000000000000000 ,
$00000001000003d1 , $0000000000000000 , $0000000000000000 , $0000000000000000 ,
$fffffffefffffc2d , $ffffffffffffffff , $ffffffffffffffff , $ffffffffffffffff ,
$d2253531 ,
create rw-order
$bfd25e8cd0364141 , $baaedce6af48a03b , $fffffffffffffffe , $ffffffffffffffff ,
$896cf21467d7d140 , $741496c20e7cf878 , $e697f5e45bcd07c6 , $9d671cd581c69bc5 ,
$402da1732fc9bebf , $4551231950b75fc4 , $0000000000000001 , $0000000000000000 ,
$bfd25e8cd036413f , $baaedce6af48a03b , $fffffffffffffffe , $ffffffffffffffff ,
$5588b13f ,

create rw-generator
$59f2815b16f81798 , $029bfcdb2dce28d9 , $55a06295ce870b07 , $79be667ef9dcbbac ,
$9c47d08ffb10d4b8 , $fd17b448a6855419 , $5da4fbfc0e1108a8 , $483ada7726a3c465 ,

create rw-zero 32 allot
create rw-one 1 , 0 , 0 , 0 ,
create rw-field-three $0000000300000b73 , 0 , 0 , 0 ,
create rw-field-seven $0000000700001ab7 , 0 , 0 , 0 ,
create rw-field-twenty-one $0000001500005025 , 0 , 0 , 0 ,

: rw-equal? ( left right -- equal ) { left right -- }
    4 0 do
        left i cells + @ right i cells + @ <> if false exit then
    loop
    true ;

: rw-zero? ( value -- zero ) rw-zero rw-equal? ;

: rw-less? ( left right -- less ) { left right | a b -- }
    4 0 do
        left 3 i - cells + @ to a
        right 3 i - cells + @ to b
        a b <> if a b u< exit then
    loop
    false ;

: rw-limb ( addr index -- limb ) { addr index -- }
    addr index 2/ cells + @ index 1 and 32 * rshift rw-limb-mask and ;

: rw-store-limb ( limb addr index -- ) { limb addr index | cell-addr shift -- }
    addr index 2/ cells + to cell-addr
    index 1 and 32 * to shift
    cell-addr @ rw-limb-mask shift lshift invert and
    limb rw-limb-mask and shift lshift or cell-addr ! ;

: rw-add-raw ( left right out -- carry ) { left right out | sum carry -- }
    0 to carry
    8 0 do
        left i rw-limb right i rw-limb + carry + to sum
        sum out i rw-store-limb
        sum 32 rshift to carry
    loop
    carry ;

: rw-sub-raw ( left right out -- borrow ) { left right out | difference borrow -- }
    0 to borrow
    8 0 do
        left i rw-limb right i rw-limb - borrow - to difference
        difference out i rw-store-limb
        difference 0< if 1 else 0 then to borrow
    loop
    borrow ;

: rw-reduce-once ( value modulus out -- ) { value modulus out -- }
    value modulus rw-less? if value out 32 move else value modulus out rw-sub-raw drop then ;

: rw-mod-add ( a b modulus out -- ) { a b modulus out -- }
    a b out rw-add-raw
    out modulus rw-less? 0= or if out modulus out rw-sub-raw drop then ;

: rw-mod-sub ( a b modulus out -- ) { a b modulus out -- }
    a b out rw-sub-raw if out modulus out rw-add-raw drop then ;

create rw-mont-scratch 72 allot

: rw-mont ( a b modulus out -- ) { a b modulus out | carry value factor ninth -- }
    \ Coarsely integrated operand scanning, with eight 32-bit limbs.
    \ Every limb product plus the two carry terms fits in one 64-bit cell.
    rw-mont-scratch 72 erase
    8 0 do
        b i rw-limb to factor
        0 to carry
        8 0 do
            a i rw-limb factor * rw-mont-scratch i cells + @ + carry + to value
            value rw-limb-mask and rw-mont-scratch i cells + !
            value 32 rshift to carry
        loop
        rw-mont-scratch 64 + @ carry + to value
        value rw-limb-mask and rw-mont-scratch 64 + !
        value 32 rshift to ninth

        rw-mont-scratch @ modulus 128 + @ * rw-limb-mask and to factor
        0 to carry
        8 0 do
            modulus i rw-limb factor * rw-mont-scratch i cells + @ + carry + to value
            i if value rw-limb-mask and rw-mont-scratch i 1- cells + ! then
            value 32 rshift to carry
        loop
        rw-mont-scratch 64 + @ carry + to value
        value rw-limb-mask and rw-mont-scratch 56 + !
        value 32 rshift ninth + rw-mont-scratch 64 + !
    loop
    4 0 do
        rw-mont-scratch i 2* cells + @
        rw-mont-scratch i 2* 1+ cells + @ 32 lshift or
        out i cells + !
    loop
    rw-mont-scratch 64 + @ out modulus rw-less? 0= or
    if out modulus out rw-sub-raw drop then ;

: rw-to-mont ( a modulus out -- ) { a modulus out -- }
    a modulus 32 + modulus out rw-mont ;

: rw-from-mont ( a modulus out -- ) { a modulus out -- }
    a rw-one modulus out rw-mont ;

: rw-bit? ( addr index -- bit ) { addr index -- }
    addr index 8 / + c@ index 7 and rshift 1 and ;

: rw-pow-mont ( a exponent modulus out -- ) { a exponent modulus out -- }
    \ The caller keeps a and out in distinct buffers.
    modulus 64 + out 32 move
    256 0 do
        out out modulus out rw-mont
        exponent 255 i - rw-bit? if out a modulus out rw-mont then
    loop ;

: rw-inv-mont ( a modulus out -- ) { a modulus out -- }
    a modulus 96 + modulus out rw-pow-mont ;

create rw-scalar-scratch 32 allot

: rw-scalar-add ( a b out -- ) { a b out -- } a b rw-order out rw-mod-add ;
: rw-scalar-sub ( a b out -- ) { a b out -- } a b rw-order out rw-mod-sub ;

: rw-scalar-canonical? ( a -- canonical ) rw-order rw-less? ;

: rw-scalar-reduce ( a out -- ) { a out -- } a rw-order out rw-reduce-once ;

: rw-scalar-mul ( a b out -- ) { a b out -- }
    a rw-order rw-scalar-scratch rw-to-mont
    rw-scalar-scratch b rw-order out rw-mont ;

: rw-scalar-inv ( a out -- ) { a out -- }
    \ a must be nonzero. Use rw-zero? before calling for untrusted values.
    a rw-order rw-scalar-scratch rw-to-mont
    rw-scalar-scratch rw-order out rw-inv-mont
    out rw-order out rw-from-mont ;

: rw-digest-scalar ( digest-be out -- ) { digest-be out -- }
    \ Digest and scalar output must be in separate buffers.
    32 0 do digest-be 31 i - + c@ out i + c! loop
    out out rw-scalar-reduce ;

: rw-field-add ( a b out -- ) { a b out -- } a b rw-field out rw-mod-add ;
: rw-field-sub ( a b out -- ) { a b out -- } a b rw-field out rw-mod-sub ;
: rw-field-mul ( a b out -- ) { a b out -- } a b rw-field out rw-mont ;

: rw-point-infinity? ( point -- infinity ) { point -- }
    point rw-zero? point 32 + rw-zero? and ;

: rw-point-negate ( point out -- ) { point out -- }
    point out 32 move
    rw-zero point 32 + rw-field out 32 + rw-mod-sub ;

create rw-check-x 32 allot
create rw-check-y 32 allot
create rw-check-square 32 allot

: rw-point-canonical? ( point -- canonical ) { point -- }
    point rw-point-infinity? if true exit then
    point rw-field rw-less? point 32 + rw-field rw-less? and 0= if false exit then
    point rw-field rw-check-x rw-to-mont
    point 32 + rw-field rw-check-y rw-to-mont
    rw-check-y rw-check-y rw-check-y rw-field-mul
    rw-check-x rw-check-x rw-check-square rw-field-mul
    rw-check-square rw-check-x rw-check-x rw-field-mul
    rw-check-x rw-field-seven rw-check-x rw-field-add
    rw-check-x rw-check-y rw-equal? ;

create rw-field-sqrt-exponent $ffffffffbfffff0c , -1 , -1 , $3fffffffffffffff ,
create rw-field-half $ffffffff7ffffe17 , -1 , -1 , $7fffffffffffffff ,

: rw-decode-arkworks ( compressed point -- valid ) { compressed point | sign y -- }
    compressed 32 + c@ to sign
    sign 0<> sign 128 <> and if false exit then
    compressed rw-field rw-less? 0= if false exit then
    compressed point 32 move point 32 + to y
    point rw-field rw-check-x rw-to-mont
    rw-check-x rw-check-x rw-check-square rw-field-mul
    rw-check-square rw-check-x rw-check-x rw-field-mul
    rw-check-x rw-field-seven rw-check-x rw-field-add
    rw-check-x rw-field-sqrt-exponent rw-field rw-check-y rw-pow-mont
    rw-check-y rw-check-y rw-check-square rw-field-mul
    rw-check-square rw-check-x rw-equal? 0= if false exit then
    rw-check-y rw-field y rw-from-mont
    rw-field-half y rw-less? 128 and sign <> if point point rw-point-negate then
    true ;

\ Projective points are X,Y,Z in Montgomery form, with affine X/Z,Y/Z.
\ Reuse the complete homogeneous formulas from stdlib/secp256k1.fth.
create rw-xx 32 allot
create rw-yy 32 allot
create rw-zz 32 allot
create rw-xy 32 allot
create rw-xz 32 allot
create rw-yz 32 allot
create rw-plus 32 allot
create rw-minus 32 allot
create rw-cross-a 32 allot
create rw-cross-b 32 allot

: rw-cross ( a b c d ab cd out -- ) { a b c d ab cd out -- }
    a c rw-cross-a rw-field-add
    b d rw-cross-b rw-field-add
    rw-cross-a rw-cross-b out rw-field-mul
    out ab out rw-field-sub
    out cd out rw-field-sub ;

: rw-project-add ( left right out -- ) { left right out -- }
    left right rw-xx rw-field-mul
    left 32 + right 32 + rw-yy rw-field-mul
    left 64 + right 64 + rw-zz rw-field-mul
    left right left 32 + right 32 + rw-xx rw-yy rw-xy rw-cross
    left right left 64 + right 64 + rw-xx rw-zz rw-xz rw-cross
    left 32 + right 32 + left 64 + right 64 + rw-yy rw-zz rw-yz rw-cross
    rw-xx rw-field-three rw-xx rw-field-mul
    rw-xz rw-field-twenty-one rw-xz rw-field-mul
    rw-zz rw-field-twenty-one rw-zz rw-field-mul
    rw-yy rw-zz rw-plus rw-field-add
    rw-yy rw-zz rw-minus rw-field-sub

    rw-xy rw-minus out rw-field-mul
    rw-yz rw-xz rw-cross-a rw-field-mul
    out rw-cross-a out rw-field-sub

    rw-minus rw-plus out 32 + rw-field-mul
    rw-xx rw-xz rw-cross-a rw-field-mul
    out 32 + rw-cross-a out 32 + rw-field-add

    rw-yz rw-plus out 64 + rw-field-mul
    rw-xy rw-xx rw-cross-a rw-field-mul
    out 64 + rw-cross-a out 64 + rw-field-add ;

: rw-project-infinity ( out -- ) { out -- }
    out 96 erase
    rw-field 64 + out 32 + 32 move ;

: rw-project-from-affine ( point out -- ) { point out -- }
    point rw-point-infinity? if out rw-project-infinity exit then
    point rw-field out rw-to-mont
    point 32 + rw-field out 32 + rw-to-mont
    rw-field 64 + out 64 + 32 move ;

create rw-z-inverse 32 allot

: rw-project-to-affine ( point out -- ) { point out -- }
    point 64 + rw-zero? if out 64 erase exit then
    point 64 + rw-field rw-z-inverse rw-inv-mont
    point rw-z-inverse out rw-field-mul
    point 32 + rw-z-inverse out 32 + rw-field-mul
    out rw-field out rw-from-mont
    out 32 + rw-field out 32 + rw-from-mont ;

create rw-project-base 96 allot
create rw-project-result 96 allot

: rw-point-add ( a b out -- ) { a b out -- }
    a rw-project-base rw-project-from-affine
    b rw-project-result rw-project-from-affine
    rw-project-base rw-project-result rw-project-result rw-project-add
    rw-project-result out rw-project-to-affine ;

: rw-point-mul ( scalar point out -- ) { scalar point out | highest-bit -- }
    scalar rw-zero? point rw-point-infinity? or if out 64 erase exit then
    point rw-project-base rw-project-from-affine
    rw-project-base rw-project-result 96 move
    255 to highest-bit
    begin scalar highest-bit rw-bit? 0= while highest-bit 1- to highest-bit repeat
    highest-bit 0 ?do
        rw-project-result rw-project-result rw-project-result rw-project-add
        scalar highest-bit 1- i - rw-bit? if
            rw-project-result rw-project-base rw-project-result rw-project-add
        then
    loop
    rw-project-result out rw-project-to-affine ;

: rw-generator-mul ( scalar out -- ) { scalar out -- }
    scalar rw-generator out rw-point-mul ;
