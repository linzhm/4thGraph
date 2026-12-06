REQUIRE token-constructor.fth
REQUIRE holder-constructor.fth

( Anchor wire outpoint, rule digest, verifier batch txid and manager key. )
: cr04-identity ( bytes bytes bytes bytes -- bytes )
    cr-check-holder SWAP 32 bytes-check-size SWAP bytes-cat
    SWAP 32 bytes-check-size SWAP bytes-cat
    SWAP 36 bytes-check-size SWAP bytes-cat
    bytes-hex 435204 SWAP bytes-cat ;

: cr04-check-status ( bytes -- bytes )
    DUP bytes-hex 00 bytes= 0= IF DUP bytes-hex 01 bytes= verify THEN ;

: cr04-settlement-code ( script -- script )
    bsv-empty op-depth op-8 op-numequalverify SWAP bsv-cat-code ;

: cr04-check-code ( bytes script -- )
    DUP script-size DUP 252 > verify 173 + 32768 < verify
    script>bytes bytes-sha256
    bytes-hex a94e84806ce8b518f9749ac9f4b429b6c9a5728851293f2236c616fe02fa25d2 bytes= verify
    136 bytes-check-size 3 OP_SPLIT DROP bytes-hex 435204 bytes= verify ;

layout: cr04-lock-arguments ( identity:bytes holder:bytes status:bytes code:script --
                             code status holder identity identity code )

: cr04-token-lock ( bytes bytes bytes script -- script )
    cr04-lock-arguments cr04-check-code
    SWAP cr-check-holder bytes-cat SWAP cr04-check-status bytes-cat
    bsv-empty SWAP bsv-push op-codeseparator SWAP bsv-cat-code ;

: cr04-token-output ( cell bytes bytes bytes script -- bytes )
    cr04-token-lock DUP script-size 2 cell>le-bytes
    bytes-hex fd SWAP bytes-cat SWAP script>bytes bytes-cat
    SWAP cr-check-token-amount 8 cell>le-bytes SWAP bytes-cat ;

( Points, partner and sponsor parents, ordered outputs, action, preimage and DER. )
: cr04-holder-unlock ( bytes bytes bytes bytes bytes bytes bytes -- script )
    bytes-hex 41 bytes-cat bsv-empty SWAP bsv-push SWAP bsv-push
    cr-holder-prepend cr-holder-prepend cr-holder-prepend cr-holder-prepend cr-holder-prepend ;
