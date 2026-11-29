REQUIRE curve.fth

formula: pairing-evaluation-point ( fp fp fp fp fp -- fp fp fp fp fp )
    {: px py pz qx qy :}
    px pz int* int-from-bottom 0 prime int-rem
    py
    pz pz int* pz int* int-from-bottom 0 prime int-rem
    qx qy
;

( Evaluate at the inverse image xP*v^2 and yP*v^3 on the twist. )
( pxz, py and pz3 scale the evaluation by the G1 projective denominator. )
formula: tate-tangent ( fp fp fp fp fp fp fp fp fp fp fp fp fp fp -- fp fp fp fp fp fp fp fp fp fp fp fp fp fp fp fp fp )
    {: pxz py pz3 qx qy x y z a b c d e f :}
    y y int* let yy
    4 x yy int* int* let s
    3 x x int* int* let m
    z z int* let zz
    2 y int* let y2
    m m int* 2 s int* int- int-from-bottom 0 prime int-rem let nx

    pxz py pz3 qx qy nx
    m s nx int- int* 8 yy yy int* int* int- int-from-bottom 0 prime int-rem
    y2 z int* int-from-bottom 0 prime int-rem
    a b c d e f
    m x int* y2 y int* int- pz3 int* int-from-bottom 0 prime int-rem
    0 m zz int* pxz int* int- int-from-bottom 0 prime int-rem
    y2 zz int* z int* py int* int-from-bottom 0 prime int-rem
;

formula: tate-chord ( fp fp fp fp fp fp fp fp fp fp fp fp fp fp -- fp fp fp fp fp fp fp fp fp fp fp fp fp fp fp fp fp )
    {: pxz py pz3 qx qy x y z a b c d e f :}
    z z int* let zz
    zz z int* let zzz
    qx zz int* x int- int-from-bottom 0 prime int-rem let h
    qy zzz int* y int- int-from-bottom 0 prime int-rem let r
    h h int* let hh
    hh h int* let hhh
    x hh int* let t
    r r int* hhh int- 2 t int* int- int-from-bottom 0 prime int-rem let nx

    pxz py pz3 qx qy nx
    r t nx int- int* y hhh int* int- int-from-bottom 0 prime int-rem
    z h int* int-from-bottom 0 prime int-rem
    a b c d e f
    r x int* h y int* int- pz3 int* int-from-bottom 0 prime int-rem
    0 r zz int* pxz int* int- int-from-bottom 0 prime int-rem
    h zzz int* py int* int-from-bottom 0 prime int-rem
;

: tate-double-step ( script -- script )
    fp6-square tate-tangent fp6-mul-line
;

( The vertical lines and projective scaling vanish in the final exponent. )
( The last add in the r-loop is also vertical, so the loop stops at r-1. )
: tate-loop-code ( -- script )
    bw6-r-minus-one bsv-empty
    376 0 do
        tate-double-step
        over i bytes-bit if tate-chord fp6-mul-line then
    loop nip
;
: tate-pairing ( script -- script )
    ( P in Jacobian coordinates followed by affine Q. )
    op-2 op-pick op-0notequal op-if
        pairing-evaluation-point jac-begin fp6-one
        tate-loop-code bsv-cat-code
        fp6-save
        op-2drop op-2drop op-2drop op-2drop
        fp6-restore
    op-else
        ( P at infinity contributes the identity. )
        op-2drop op-2drop op-drop fp6-one
    op-endif
;

: fp6-frobenius ( script -- script )
    bw6-rho1 bsv-num-be bw6-rho2 bsv-num-be bw6-rho3 bsv-num-be
    bw6-rho4 bsv-num-be bw6-rho5 bsv-num-be fp6-frobenius-coefficients
;
: fp6-hard-power ( -- script )
    bw6-hard-exponent bsv-empty fp6-copy
    1143 0 do
        fp6-square
        over i bytes-bit if fp6-copy-base fp6-mul then
    loop nip
    fp6-save fp6-drop fp6-restore
;
: require-pairing-identity ( script -- script )
    fp6-require-nonzero
    fp6-copy fp6-frobenius fp6-mul
    fp6-hard-power bsv-cat-code
    ( After the easy power p+1 and the hard power h, require the Fp3 subfield. )
    fp6-require-fp3
;
