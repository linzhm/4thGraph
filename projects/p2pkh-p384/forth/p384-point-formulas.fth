REQUIRE BSV
range: p384-coordinate script-int $-fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffeffffffff0000000000000000fffffffe $fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffeffffffff0000000000000000ffffffff ;
range: p384-prime script-int $fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffeffffffff0000000000000000ffffffff $fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffeffffffff000000000000000100000000 ;
range: p384-3b script-int $19938ef7a6bcb7adc9aa1043abe8874b4858d54cfb83c336093c19adf03a96125302acaa9e8c74d77f915ac77bc480cf $19938ef7a6bcb7adc9aa1043abe8874b4858d54cfb83c336093c19adf03a96125302acaa9e8c74d77f915ac77bc480d0 ;
formula: p384-double-finite ( p384-coordinate p384-coordinate p384-coordinate -- p384-coordinate p384-coordinate p384-coordinate )
    {: x y z :}
    3 x z int- x z int+ int* int* let w
    2 y z int* int* let s
    y s int* let r
    2 x r int* int* let b
    w w int* 2 b int* int- let h

    h s int* int-from-bottom 0 p384-prime int-rem
    b h int- w int* 2 r r int* int* int- int-from-bottom 0 p384-prime int-rem
    s s int* s int* int-from-bottom 0 p384-prime int-rem
;

formula: p384-joint3-add ( p384-coordinate p384-coordinate p384-coordinate p384-coordinate p384-coordinate p384-coordinate -- p384-coordinate p384-coordinate p384-coordinate )
    {: x1 y1 z1 x2 y2 z2 :}
    x1 x2 int* let xx
    y1 y2 int* let yy
    z1 z2 int* let zz
    x1 y1 int+ x2 y2 int+ int* xx int- yy int- let xy
    x1 z1 int+ x2 z2 int+ int* xx int- zz int- let xz
    y1 z1 int+ y2 z2 int+ int* yy int- zz int- let yz

    -3 xz int* int-from-bottom 1 p384-3b zz int* int+ let h
    yy h int- let minus
    yy h int+ let plus
    -3 zz int* let azz
    3 xx int* azz int+ let t
    int-from-bottom 1 p384-3b xz int* 3 xx azz int- int* int- let k

    xy minus int* yz k int* int- int-from-bottom 0 p384-prime int-rem
    minus plus int* t k int* int+ int-from-bottom 0 p384-prime int-rem
    yz plus int* xy t int* int+ int-from-bottom 0 p384-prime int-rem
;

: p384-double-point ( script -- script )
    ( Doubling a point at infinity preserves the input point. )
    op-dup op-0notequal op-if
        p384-double-finite
    op-endif
;
