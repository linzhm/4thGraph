REQUIRE ../../forth/managed-shared-constructor.fth

: cr07-identity ( bytes bytes bytes bytes -- bytes )
    cr06-identity 3 OP_SPLIT NIP bytes-hex 435207 SWAP bytes-cat ;

: cr07-settlement-code ( script -- script ) cr06-settlement-code ;

( Pin the dataflow build of the experimental settlement entry. )
: cr07-check-code ( bytes script -- )
    DUP script-size DUP 252 > verify 173 + 32768 < verify
    script>bytes bytes-sha256
    bytes-hex 056beadf2d98b2f790bd67a2dfc65d6baf1365e781a9a185e08f689ebcee3e44 bytes= verify
    136 bytes-check-size 3 OP_SPLIT DROP bytes-hex 435207 bytes= verify ;

: cr07-token-lock ( bytes bytes bytes script -- script )
    cr04-lock-arguments cr07-check-code
    SWAP cr-check-holder bytes-cat SWAP cr04-check-status bytes-cat
    bsv-empty SWAP bsv-push op-codeseparator SWAP bsv-cat-code ;

: cr07-token-output ( cell bytes bytes bytes script -- bytes )
    cr07-token-lock DUP script-size 2 cell>le-bytes
    bytes-hex fd SWAP bytes-cat SWAP script>bytes bytes-cat
    SWAP cr-check-token-amount 8 cell>le-bytes SWAP bytes-cat ;

: cr07-holder-unlock ( bytes bytes bytes bytes bytes bytes bytes bytes -- script )
    cr06-holder-unlock ;
