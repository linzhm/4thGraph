REQUIRE stdlib/secp256k1.fth

: halo2-pallas-add ( script -- script )
    ( Complete homogeneous a=0 addition. Preserve the stack below the two points. )
    ( The field prime sits below the point operands. Pallas has 3*b = 15. )
    1 swap
    ( Compute xy = x1*y2+x2*y1, t = 3*x1*x2 and zr = xy*t. )
    op-over 6 script-pick-depth op-mul 3 script-pick-depth 6 script-pick-depth op-mul op-add
    op-3 7 script-pick-depth 5 script-pick-depth op-mul op-mul op-2dup op-mul

    ( Consume both X coordinates to compute xz = x1*z2+x2*z1 and k = 3*b*xz. )
    15 bsv-num op-9 op-roll 5 script-pick-depth op-mul
    op-7 op-roll 8 script-pick-depth op-mul op-add op-over op-mul

    ( h = 3*b*z1*z2. Form plus = y1*y2+h and minus = y1*y2-h. )
    7 script-pick-depth 6 script-pick-depth op-mul op-rot op-mul
    8 script-pick-depth 7 script-pick-depth op-mul op-2dup op-add op-swap op-rot op-sub

    ( Compute Y = minus*plus+t*k, then consume y and z to get yz. )
    op-2dup op-mul op-5 op-roll 4 script-pick-depth op-mul op-add
    op-9 op-roll op-7 op-roll op-mul op-7 op-roll op-8 op-roll op-mul op-add

    ( Reduce X = xy*minus-yz*k and the staged Y. Compute Z = yz*plus+zr. )
    op-rot op-6 op-roll op-mul op-over op-5 op-roll op-mul op-sub
    over 5 secp256k1-reduce-point-coordinate op-rot over 5 secp256k1-reduce-point-coordinate
    op-2swap op-mul op-3 op-roll op-add swap 3 secp256k1-reduce-point-coordinate
;

: halo2-pallas-mixed-add ( script -- script )
    ( Complete a=0 addition with right-hand Z=1. Input: X1 Y1 Z1 x2 y2. )
    ( The field prime sits below the point operands. Pallas has 3*b = 15. )
    1 swap

    ( Form t = 3*x1*x2, xy = x1*y2+x2*y1 and zr = xy*t. )
    op-over 5 script-pick-depth op-mul op-3 op-mul
    op-over 6 script-pick-depth op-mul 3 script-pick-depth 6 script-pick-depth op-mul op-add
    op-2dup op-mul

    ( Form xz = x1+z1*x2 and k = 3*b*xz. )
    15 bsv-num 6 script-pick-depth op-6 op-roll op-mul op-8 op-roll op-add op-over op-mul

    ( Combine yy = y1*y2 and h = 3*b*z1. Consume y and z to form yz = y1+z1*y2. )
    7 script-pick-depth 6 script-pick-depth op-mul op-rot 7 script-pick-depth op-mul
    op-2dup op-sub op-8 op-roll op-8 op-roll op-mul op-8 op-roll op-add
    op-2swap op-add ( plus = yy+h, with minus = yy-h underneath yz. )

    ( Stage yz*plus for Z. Compute X = xy*minus-yz*k. )
    op-2dup op-mul op-rot 4 script-pick-depth op-mul
    op-6 op-roll 4 script-pick-depth op-mul op-swap op-sub
    over 7 secp256k1-reduce-point-coordinate

    ( Y = minus*plus+t*k. Z = yz*plus+zr. )
    op-2swap op-mul op-5 op-roll op-4 op-roll op-mul op-add
    over 4 secp256k1-reduce-point-coordinate
    op-2swap op-add swap 3 secp256k1-reduce-point-coordinate
;

: halo2-pallas-double ( script -- script ) 1 15 secp256k1-double-with-coefficient ;

( The shared double-pair bound for coefficients up to 21 covers Pallas 3*b = 15. )
: halo2-pallas-double-pair ( script -- script ) 1 15 secp256k1-double-pair-with-coefficient ;
