REQUIRE managed-fresh-constructor.fth

( Anchor wire outpoint, rule digest, verifier lock-field hash and manager key. )
: cr06-identity ( bytes bytes bytes bytes -- bytes )
    cr05-identity 3 OP_SPLIT NIP bytes-hex 435206 SWAP bytes-cat ;

: cr06-settlement-code ( script -- script ) cr05-settlement-code ;

: cr06-check-code ( bytes script -- )
    DUP script-size DUP 252 > verify 173 + 32768 < verify
    script>bytes bytes-sha256
    bytes-hex 93af3d382aeabcd1a9af1fec8802ef540ccfd3bf3033c37711e7effca6540cb4 bytes= verify
    136 bytes-check-size 3 OP_SPLIT DROP bytes-hex 435206 bytes= verify ;

: cr06-token-lock ( bytes bytes bytes script -- script )
    cr04-lock-arguments cr06-check-code
    SWAP cr-check-holder bytes-cat SWAP cr04-check-status bytes-cat
    bsv-empty SWAP bsv-push op-codeseparator SWAP bsv-cat-code ;

: cr06-token-output ( cell bytes bytes bytes script -- bytes )
    cr06-token-lock DUP script-size 2 cell>le-bytes
    bytes-hex fd SWAP bytes-cat SWAP script>bytes bytes-cat
    SWAP cr-check-token-amount 8 cell>le-bytes SWAP bytes-cat ;

( The verifier parent field is empty at the second token input of a merge. )
: cr06-holder-unlock ( bytes bytes bytes bytes bytes bytes bytes bytes -- script )
    cr05-holder-unlock ;
