REQUIRE p384-point-formulas.fth

( The table contains [u]G+[v]Q in row-major order for 0 <= u,v < 8.
  The fixed generator rows start with offline P-384 generator multiples.
  The signer supplies Q at spend time and Script computes the Q row. )

: p384-copy-point ( script cell -- script )
    dup 2 = IF
        drop op-3dup
    ELSE
        swap over bsv-num op-pick over bsv-num op-pick swap bsv-num op-pick
    THEN
;

: p384-joint3-q-row ( script -- script )
    op-0 op-1 op-0 op-fromaltstack op-fromaltstack op-1
    op-3dup p384-double-point
    3 1 DO
        op-3dup i 6 * 2 + p384-copy-point p384-joint3-add
        i 3 * 2 + p384-copy-point p384-double-point
    LOOP
    op-3dup 20 p384-copy-point p384-joint3-add
;

: p384-joint3-row ( script cell -- script )
    8 1 DO
        swap i 3 * 1 - p384-copy-point swap
        swap over 24 * 2 + p384-copy-point p384-joint3-add swap
    LOOP drop
;

: p384-joint3-digits ( script -- script )
    op-over op-8 op-mod op-8 op-mul op-over op-8 op-mod op-add op-toaltstack
    op-8 op-div op-swap op-8 op-div op-swap
;

: p384-joint3-select ( script cell -- script )
    swap op-fromaltstack op-3 op-mul swap bsv-num
    op-swap op-sub op-dup op-pick op-swap op-dup op-pick op-swap op-1sub op-pick
;

: p384-joint3-step ( script -- script )
    p384-double-point p384-double-point p384-double-point
    195 p384-joint3-select p384-joint3-add
;

: p384-window ( script -- script )
    p384-joint3-q-row
    bytes-hex aa87ca22be8b05378eb1c71ef320ad746e1d3b628ba79b9859f741e082542a385502f25dbf55296c3a545e3872760ab7 bsv-num-be
    bytes-hex 3617de4a96262c6f5d9e98bf9292dc29f8f41dbd289a147ce9da3113b5f0b8c00a60b1ce1d7e819d7a431d7c90ea0e5f bsv-num-be
    op-1 1 p384-joint3-row
    bytes-hex 08d999057ba3d2d969260045c55b97f089025959a6f434d651d207d19fb96e9e4fe0e86ebe0e64f85b96a9c75295df61 bsv-num-be
    bytes-hex 8e80f1fa5b1b3cedb7bfe8dffd6dba74b275d875bc6cc43e904e505f256ab4255ffd43e94d39e22d61501e700a940e80 bsv-num-be
    op-1 2 p384-joint3-row
    bytes-hex 077a41d4606ffa1464793c7e5fdc7d98cb9d3910202dcd06bea4f240d3566da6b408bbae5026580d02d7e5c70500c831 bsv-num-be
    bytes-hex c995f7ca0b0c42837d0bbe9602a9fc998520b41c85115aa5f7684c0edc111eacc24abd6be4b5d298b65f28600a2f1df1 bsv-num-be
    op-1 3 p384-joint3-row
    bytes-hex 138251cd52ac9298c1c8aad977321deb97e709bd0b4ca0aca55dc8ad51dcfc9d1589a1597e3a5120e1efd631c63e1835 bsv-num-be
    bytes-hex cacae29869a62e1631e8a28181ab56616dc45d918abc09f3ab0e63cf792aa4dced7387be37bba569549f1c02b270ed67 bsv-num-be
    op-1 4 p384-joint3-row
    bytes-hex 11de24a2c251c777573cac5ea025e467f208e51dbff98fc54f6661cbe56583b037882f4a1ca297e60abcdbc3836d84bc bsv-num-be
    bytes-hex 8fa696c77440f92d0f5837e90a00e7c5284b447754d5dee88c986533b6901aeb3177686d0ae8fb33184414abe6c1713a bsv-num-be
    op-1 5 p384-joint3-row
    bytes-hex 627be1acd064d2b2226fe0d26f2d15d3c33ebcbb7f0f5da51cbd41f26257383021317d7202ff30e50937f0854e35c5df bsv-num-be
    bytes-hex 09766a4cb3f8b1c21be6dda6c14f1575b2c95352644f774c99864f613715441604c45b8d84e165311733a408d3f0f934 bsv-num-be
    op-1 6 p384-joint3-row
    bytes-hex 283c1d7365ce4788f29f8ebf234edffead6fe997fbea5ffa2d58cc9dfa7b1c508b05526f55b9ebb2040f05b48fb6d0e1 bsv-num-be
    bytes-hex 9475c99061e41b88ba52efdb8c1690471a61d867ed799729d9c92cd01dbd225630d84ede32a78f9e64664cdac512ef8c bsv-num-be
    op-1 7 p384-joint3-row
    op-fromaltstack op-fromaltstack op-swap
    bsv-empty p384-joint3-digits 128 bsv-repeat-code bsv-cat-code
    op-2drop 192 p384-joint3-select
    bsv-empty p384-joint3-step 127 bsv-repeat-code bsv-cat-code
;
