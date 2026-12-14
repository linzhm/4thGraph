REQUIRE BSV

bytes-param: image-id 32 ;

( Append the two SHA-256 tagged-struct hashes for ReceiptClaim::ok. )
( The runtime stack holds the checked SHA-256 of the journal. )
: append-ok-claim ( script -- script )
    bytes-hex 77eafeb366a78b47747de0d7bb176284085ff5564887009a5be63da32d3559d4
    bsv-push op-swap op-cat
    bytes-hex 00000000000000000000000000000000000000000000000000000000000000000200
    bsv-push op-cat op-sha256

    bytes-hex cb1fefcd1f2d9a64975cbbbf6e161e2914434b0cbb9960b84df5d717e86b48af
    bytes-hex 0000000000000000000000000000000000000000000000000000000000000000 bytes-cat
    image-id bytes-cat
    bytes-hex a3acc27117418996340b84e5a90f3ef4c49d22c79e44aad822ec9c313e1eb8e2 bytes-cat
    bsv-push op-swap op-cat
    bytes-hex 00000000000000000400 bsv-push op-cat op-sha256 ;

( Runtime step: encoded remaining -- encoded' remaining'. )
( Take a little-endian digest half and append its canonical Montgomery u32. )
: append-claim-half ( script -- script )
    2 bsv-num op-split op-swap
    bytes-hex 00 bsv-push op-cat op-bin2num
    268435454 bsv-num op-mul 2013265921 bsv-num op-mod 4 bsv-num op-num2bin
    op-rot op-swap op-cat op-swap ;

( Claim arithmetic above from projects/risc0-succinct-receipt at e9fa4508. )
( Fragment only. Never use as a lock. Requires the native bound ALL preimage )
( and locking state. Caller must authenticate issuance context and the entire )
( succinct seal including these expected globals. No truth value is emitted. )
: v8-range ( script cell cell -- script )
    rot rot bsv-num op-split op-nip swap bsv-num op-split op-drop ;

: settle-v8-claim ( script -- script )
    ( journal preimage state -- preimage state claim )
    op-size 137 bsv-num op-numequalverify
    op-rot op-size 584 bsv-num op-numequalverify
    op-dup 0 40 v8-range bytes-hex 594e534449523038 image-id bytes-cat bsv-push op-equalverify
    op-dup 212 32 v8-range 3 bsv-num op-pick 68 32 v8-range op-equalverify
    op-dup 244 32 v8-range
    bytes-hex 0000000000000000000000000000000000000000000000000000000000000000 bsv-push op-equalverify
    op-dup 276 92 v8-range 2 bsv-num op-pick 1 92 v8-range op-equalverify
    op-dup 580 4 v8-range 2 bsv-num op-pick 93 4 v8-range op-equalverify
    op-sha256 append-ok-claim ;

: settle-v8-globals ( script -- script )
    ( journal preimage state -- preimage state expected-globals )
    settle-v8-claim
    bytes-hex d2797745000000007382274800000000d84be82d0000000053bf772300000000bcfc552c00000000234e031700000000344d5f2c000000006e506c5100000000
    bsv-push op-swap
    16 0 do append-claim-half loop
    op-drop ;
