REQUIRE extension.fth
REQUIRE constants.fth

( Coordinates are Jacobian X,Y,Z; affine x=X/Z^2 and y=Y/Z^3. )
formula: curve-residual ( fp fp fp -- fp )
    {: x y b :}
    y y int* x x int* x int* int- b int- int-from-bottom 0 prime int-rem
;
formula: jac-double ( fp fp fp -- fp fp fp )
    {: x y z :}
    y y int* let yy
    4 x yy int* int* let s
    3 x x int* int* let m
    m m int* 2 s int* int- int-from-bottom 0 prime int-rem let nx
    nx
    m s nx int- int* 8 yy yy int* int* int- int-from-bottom 0 prime int-rem
    2 y z int* int* int-from-bottom 0 prime int-rem
;
formula: jac-mixed-add ( fp fp fp fp fp -- fp fp fp fp fp )
    {: qx qy x y z :}
    z z int* let zz
    qx zz int* x int- int-from-bottom 0 prime int-rem let h
    qy zz int* z int* y int- int-from-bottom 0 prime int-rem let r
    h h int* let hh
    hh h int* let hhh
    x hh int* let t
    r r int* hhh int- 2 t int* int- int-from-bottom 0 prime int-rem let nx
    qx qy nx
    r t nx int- int* y hhh int* int- int-from-bottom 0 prime int-rem
    z h int* int-from-bottom 0 prime int-rem
;
formula: jac-mixed-differences ( fp fp fp fp fp -- fp fp fp fp fp fp fp )
    {: qx qy x y z :}
    z z int* let zz
    qx qy x y z
    qx zz int* x int- int-from-bottom 0 prime int-rem
    qy zz int* z int* y int- int-from-bottom 0 prime int-rem
;
formula: jac-opposite-residuals ( fp fp fp fp fp -- fp fp )
    {: qx qy x y z :}
    z z int* let zz
    x qx zz int* int- int-from-bottom 0 prime int-rem
    y qy zz int* z int* int+ int-from-bottom 0 prime int-rem
;

: jac-discard-base ( script -- script )
    op-4 op-roll op-drop op-3 op-roll op-drop
;
: jac-begin ( script -- script )
    op-2dup op-1
;

( Scalar multiplication starts at the leading 1. An exceptional add poisons )
( Z to zero and it remains zero in all later rounds. For scalars in [1,r-1] )
( and order-r bases no step has an exceptional add or double. )
: jac-scalar ( bytes -- script )
    bsv-empty jac-begin
    376 0 do
        over bytes-bit-length i 1 + > if
            jac-double
            over i bytes-bit if jac-mixed-add then
        then
    loop
    nip
;

: check-subgroup ( script -- script )
    op-2dup
    bw6-r-minus-one jac-scalar bsv-cat-code
    op-dup op-0notequal op-verify
    jac-opposite-residuals
    op-0 op-numequalverify op-0 op-numequalverify
;
: check-g1 ( script -- script )
    op-2dup op-1negate curve-residual op-0 op-numequalverify
    check-subgroup
;
: check-g2 ( script -- script )
    op-2dup op-4 curve-residual op-0 op-numequalverify
    check-subgroup
;

( Q followed by finite Jacobian T. The two possible cases H=0 are )
( T=Q doubles and T=-Q yields Z=0 in the mixed-add formula. )
: jac-add-constant ( script -- script )
    jac-mixed-differences op-boolor
    op-if
        jac-mixed-add
    op-else
        jac-double
    op-endif
    jac-discard-base
;
