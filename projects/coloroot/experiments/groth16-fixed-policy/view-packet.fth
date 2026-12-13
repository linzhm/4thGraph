REQUIRE token-proof-values.fth

: fixed-policy-view-packet ( script -- script )
    ( The verifier links both fixed policy limbs. Supply only the two dynamic limbs. )
    16 bsv-num op-split op-swap same-spend-reverse-limb
    op-swap same-spend-reverse-limb op-cat
;
