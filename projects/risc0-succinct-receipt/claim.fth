REQUIRE BSV

bytes-param: image-id 32 ;
bytes-param: journal-sha256 32 ;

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

( Runtime spend stack: journal raw-seal-globals -- true. )
( This word binds the recursion public output. The STARK must authenticate it. )
: check-claim-output ( -- script )
    bsv-empty
    op-size 128 bsv-num op-numequalverify
    64 bsv-num op-split op-swap
    ( Eight Montgomery u32 control-root words, each followed by a zero u32. )
    bytes-hex d2797745000000007382274800000000d84be82d0000000053bf772300000000bcfc552c00000000234e031700000000344d5f2c000000006e506c5100000000
    bsv-push op-equalverify
    op-swap op-size 64 bsv-num op-lessthanorequal op-verify op-sha256
    op-dup journal-sha256 bsv-push op-equalverify
    append-ok-claim
    0 bsv-num op-swap
    16 0 do append-claim-half loop
    op-drop op-equal ;
