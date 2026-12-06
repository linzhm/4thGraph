REQUIRE settlement-managed-fresh.fth

( CR06 retains the managed identity and fresh verifier lock commitment.
  A merge checks that commitment at actual vin 0. All other single-token
  spends check it at their sole token input. )

lock: settle ( points:bytes other:bytes sponsor:bytes proof:bytes ordered:bytes action:bytes signature:bytes
               preimage:bytes state:bytes )
    preimage 4 take bytes-hex 02000000 OP_EQUALVERIFY
    preimage DUP length 8 - skip bytes-hex 0000000041000000 OP_EQUALVERIFY
    points length 108 = IF bytes-hex ffffffffffffffffffffffff
    ELSE bytes-hex ffffffffffffffffffffffffffffffff THEN
    OP_HASH256 preimage 36 skip 32 take OP_EQUALVERIFY

    state 170 bytes-check-size 3 take bytes-hex 435206 OP_EQUALVERIFY
    signature DUP length 1 - skip bytes-hex 41 OP_EQUALVERIFY
    points input-vector
    points OP_HASH256 preimage 4 skip 32 take OP_EQUALVERIFY

    ( Only the second actual token input of a merge omits the parent.
      Its transfer branch opens the actual first input and checks the same
      active covenant and immutable asset, so that input enforces the pin. )
    points length 144 = IF
        preimage own-point points second-point OP_EQUAL
    ELSE
        0
    THEN
    IF
        proof length 0= verify
    ELSE
        proof points proof-point fresh-proof-commitment state fresh-proof-field-hash OP_EQUALVERIFY
    THEN

    ordered OP_HASH256 preimage output-hash OP_EQUALVERIFY

    action bytes-hex 00 OP_EQUAL IF
        state managed-status bytes-hex 00 OP_EQUALVERIFY
        signature state managed-holder OP_CHECKSIGVERIFY

        points length 108 = IF
            preimage own-point points first-point OP_EQUALVERIFY
            other length 0= verify
            preimage own-amount
        ELSE
            preimage own-point points first-point OP_EQUAL
            IF 1 ELSE preimage own-point points second-point OP_EQUAL THEN verify
            preimage own-amount
            other points preimage own-point other-point opened-output
            preimage tx-code state managed-asset active-amount +
        THEN

        ordered length preimage tx-code managed-size 35 + < IF
            ordered preimage tx-code managed-size skip
            sponsor points sponsor-point sponsor-output check-change
            ordered preimage tx-code state managed-asset first-active-amount
        ELSE
            points length 108 = verify
            ordered preimage tx-code managed-size 2 * skip
            sponsor points sponsor-point sponsor-output check-change
            ordered preimage tx-code state managed-asset first-active-amount
            ordered preimage tx-code state managed-asset second-active-amount +
        THEN
        = verify
    ELSE
        points 108 bytes-check-size DROP
        preimage own-point points first-point OP_EQUALVERIFY
        other length 0= verify
        signature state managed-manager OP_CHECKSIGVERIFY

        ordered preimage tx-code managed-size skip
        sponsor points sponsor-point sponsor-output check-change
        ordered preimage tx-code managed-size take
        preimage tx-code state managed-asset managed-record
        DUP managed-output-holder state managed-holder OP_EQUALVERIFY

        action bytes-hex 01 OP_EQUAL IF
            state managed-status bytes-hex 00 OP_EQUALVERIFY
            DUP managed-output-status bytes-hex 01 OP_EQUALVERIFY
        ELSE
            action bytes-hex 02 OP_EQUALVERIFY
            state managed-status bytes-hex 01 OP_EQUALVERIFY
            DUP managed-output-status bytes-hex 00 OP_EQUALVERIFY
        THEN
        cr-amount preimage own-amount = verify
    THEN
    preimage bind-forkid-all verify ;
