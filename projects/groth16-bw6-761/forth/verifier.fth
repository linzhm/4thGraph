REQUIRE tate.fth

bytes-param: alpha-x 96 ;
bytes-param: alpha-y 96 ;
bytes-param: beta-x 96 ;
bytes-param: beta-y 96 ;
bytes-param: gamma-x 96 ;
bytes-param: gamma-y 96 ;
bytes-param: delta-x 96 ;
bytes-param: delta-y 96 ;
bytes-param: ic0-x 96 ;
bytes-param: ic0-y 96 ;
bytes-param: ic1-x 96 ;
bytes-param: ic1-y 96 ;
bytes-param: public-scalar 48 ;

: read-coordinate ( script -- script )
    96 bsv-num op-split op-toaltstack
    ( Force unsigned interpretation before comparing with p. )
    op-0 op-1 op-num2bin op-cat op-bin2num
    op-dup op-depth op-1sub op-pick op-lessthan op-verify
    op-fromaltstack
;
: read-proof ( script -- script )
    op-depth op-1 op-numequalverify
    op-size 576 bsv-num op-numequalverify
    bw6-prime bsv-num-be op-swap
    bsv-empty read-coordinate 6 bsv-repeat-code bsv-cat-code
    op-drop
;

: key-alpha ( script -- script )
    alpha-x bsv-num-be alpha-y bsv-num-be check-g1
;
: key-beta ( script -- script )
    beta-x bsv-num-be beta-y bsv-num-be check-g2
;
: key-gamma ( script -- script )
    gamma-x bsv-num-be gamma-y bsv-num-be check-g2
;
: key-delta ( script -- script )
    delta-x bsv-num-be delta-y bsv-num-be check-g2
;
: key-ic0 ( script -- script )
    ic0-x bsv-num-be ic0-y bsv-num-be check-g1
;
: key-ic1 ( script -- script )
    ic1-x bsv-num-be ic1-y bsv-num-be check-g1
;
: key-input ( script -- script )
    key-ic1
    public-scalar bytes-bit-length 0 > if
        public-scalar jac-scalar bsv-cat-code jac-discard-base
        key-ic0
        op-4 op-roll op-4 op-roll op-4 op-roll
        jac-add-constant
    else
        op-2drop key-ic0 op-1
    then
;

: verifier-core ( -- script )
    bsv-empty read-proof
    ( Stack holds A, B, C. Handle C first and leave A and B below it. )
    check-g1 op-negate op-1 key-delta tate-pairing fp6-save
    check-g2
    op-2over check-g1 op-2drop
    op-1 op-rot op-rot tate-pairing
    fp6-restore fp6-mul fp6-save
    key-alpha op-negate op-1 key-beta tate-pairing
    fp6-restore fp6-mul fp6-save
    key-input op-swap op-negate op-swap key-gamma tate-pairing
    fp6-restore fp6-mul
    require-pairing-identity
    op-drop op-1
;

( A template ID commits to the VK, fixed statement, profile and core hash. )
: bind-template ( script bytes -- script )
    bsv-empty swap bsv-push op-drop swap bsv-cat-code
;
