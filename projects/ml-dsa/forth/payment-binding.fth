REQUIRE stdlib/script-fragments.fth

( Native scriptCode excludes the preceding verifier and contains the payment tag. )
: ml-dsa-payment-tag ( script -- script )
    op-2 op-drop op-nop ;

: ml-dsa-ordinary-suffix ( script -- script )
    ml-dsa-payment-tag op-endif op-checksig ;

: ml-dsa-companion-suffix ( script -- script )
    ml-dsa-payment-tag op-if op-checksigverify op-else op-codeseparator ml-dsa-ordinary-suffix ;

: ml-dsa-bip143-shape ( script bytes -- script ) { code suffix -- }
    code op-over op-size suffix OP_SIZE nip 157 + bsv-num op-numequalverify
    104 bsv-num op-split op-nip
    suffix OP_SIZE nip 1+ bsv-num op-split op-drop
    suffix OP_SIZE nip cell>byte suffix bytes-cat bsv-push op-equalverify ;

( Stack: preimage signature companion-selector. Keep selector and sighash on altstack. )
: ml-dsa-check-authorization ( script -- script )
    op-depth op-3 op-numequalverify
    op-dup op-0 op-equal op-over op-1 op-equal op-boolor op-verify
    op-dup op-toaltstack
    op-2 op-pick op-size op-4 op-sub op-split op-nip
    op-1 op-split bytes-hex 000000 bsv-push op-equalverify
    op-dup bytes-hex 5f bsv-push op-and op-bin2num
    65 bsv-num 68 bsv-num op-within op-verify
    op-toaltstack op-if
        op-fromaltstack op-dup op-toaltstack
        bytes-hex 7f bsv-push op-and bytes-hex 43 bsv-push op-equalverify
        bsv-empty ml-dsa-companion-suffix script>bytes ml-dsa-bip143-shape
        op-over bsv-empty ml-dsa-companion-suffix script-size 117 + bsv-num op-split op-nip
        32 bsv-num op-split op-drop op-0 32 bsv-num op-num2bin op-equalverify
    op-else
        op-fromaltstack op-dup op-toaltstack bytes-hex 20 bsv-push op-and
        bytes-hex 20 bsv-push op-equal op-notif
            bsv-empty ml-dsa-ordinary-suffix script>bytes ml-dsa-bip143-shape
        op-endif
    op-endif ;

: ml-dsa-reverse-digest ( script -- script )
    ( Swap byte groups within a 32-byte field, then exchange its halves. )
    1
    1 4 script-field-byte-swap
    2 3 script-field-byte-swap
    4 2 script-field-byte-swap
    8 1 script-field-byte-swap drop
    op-16 op-split op-swap op-cat ;

: ml-dsa-fixed-key-x ( -- bytes )
    bytes-hex 79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798 ;

: ml-dsa-curve-order ( -- bytes )
    bytes-hex fffffffffffffffffffffffffffffffebaaedce6af48a03bbfd25e8cd0364141 ;

: ml-dsa-binding-der ( script -- script )
    ml-dsa-reverse-digest
    bytes-hex 00 bsv-push op-cat op-bin2num ml-dsa-fixed-key-x bsv-num-be op-add
    ml-dsa-curve-order bsv-num-be op-tuck op-mod op-dup op-verify op-tuck op-sub op-min
    op-size op-toaltstack 32 bsv-num op-num2bin ml-dsa-reverse-digest
    32 bsv-num op-fromaltstack op-sub op-split op-nip op-size op-tuck op-toaltstack op-cat
    bytes-hex 0220 ml-dsa-fixed-key-x bytes-cat bytes-hex 02 bytes-cat bsv-push
    op-swap op-cat op-fromaltstack 36 bsv-num op-add
    bytes-hex 30 bsv-push op-swap op-cat op-swap op-cat ;

: ml-dsa-copy-binding-key ( script -- script )
    op-dup op-4 op-split op-nip 32 bsv-num op-split op-drop op-2 op-swap op-cat ;

( The companion signature's s shares its low 31 bytes with the fixed key's x. )
: ml-dsa-companion-der ( script -- script )
    op-over op-1 op-split op-nip op-dup op-1 op-split op-nip
    bytes-hex 02207a bsv-push op-swap op-cat op-cat
    bytes-hex 30440220 bsv-push op-swap op-cat ;

: ml-dsa-bind-input ( script -- script )
    ml-dsa-binding-der ml-dsa-copy-binding-key
    op-swap op-fromaltstack op-cat op-swap
    op-fromaltstack op-dup op-if op-toaltstack
        op-over op-size op-1sub op-split op-nip bytes-hex 20 bsv-push op-or
        ml-dsa-companion-der op-swap op-cat op-over op-fromaltstack
    op-endif op-codeseparator ml-dsa-companion-suffix ;
