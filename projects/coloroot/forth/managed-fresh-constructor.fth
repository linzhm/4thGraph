REQUIRE managed-constructor.fth

( Anchor wire outpoint, rule digest, verifier lock-field hash and manager key. )
: cr05-identity ( bytes bytes bytes bytes -- bytes )
    cr04-identity 3 OP_SPLIT NIP bytes-hex 435205 SWAP bytes-cat ;

: cr05-settlement-code ( script -- script )
    bsv-empty op-depth op-9 op-numequalverify SWAP bsv-cat-code ;

: cr05-check-code ( bytes script -- )
    DUP script-size DUP 252 > verify 173 + 32768 < verify
    script>bytes bytes-sha256
    bytes-hex b7fab748a77596f55d54b46b489f499c96888db208dc0fa459d4e4a16c97ca40 bytes= verify
    136 bytes-check-size 3 OP_SPLIT DROP bytes-hex 435205 bytes= verify ;

: cr05-token-lock ( bytes bytes bytes script -- script )
    cr04-lock-arguments cr05-check-code
    SWAP cr-check-holder bytes-cat SWAP cr04-check-status bytes-cat
    bsv-empty SWAP bsv-push op-codeseparator SWAP bsv-cat-code ;

: cr05-token-output ( cell bytes bytes bytes script -- bytes )
    cr05-token-lock DUP script-size 2 cell>le-bytes
    bytes-hex fd SWAP bytes-cat SWAP script>bytes bytes-cat
    SWAP cr-check-token-amount 8 cell>le-bytes SWAP bytes-cat ;

( Points, partner, sponsor and verifier parents, ordered outputs, action, preimage and DER. )
: cr05-holder-unlock ( bytes bytes bytes bytes bytes bytes bytes bytes -- script )
    bytes-hex 41 bytes-cat bsv-empty SWAP bsv-push SWAP bsv-push
    cr-holder-prepend cr-holder-prepend cr-holder-prepend
    cr-holder-prepend cr-holder-prepend cr-holder-prepend ;
