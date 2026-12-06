REQUIRE BSV

: cr-supply ( -- cell ) 10000 ;

: cr-check-token-amount ( cell -- cell )
    DUP 0 > verify DUP cr-supply > 0= verify ;

: cr-check-tag ( bytes -- bytes )
    3 bytes-check-size
    DUP bytes-hex 435202 bytes= 0= IF DUP bytes-hex 435203 bytes= verify THEN ;

: cr-token-identity ( bytes bytes cell bytes bytes -- bytes )
    32 bytes-check-size SWAP 32 bytes-check-size SWAP bytes-cat
    SWAP 4 cell>le-bytes SWAP bytes-cat
    SWAP 32 bytes-check-size SWAP bytes-cat
    SWAP cr-check-tag SWAP bytes-cat ;

: cr-check-identity ( bytes -- bytes )
    103 bytes-check-size DUP 3 OP_SPLIT DROP cr-check-tag DROP ;

: cr-check-holder ( bytes -- bytes )
    33 bytes-check-size
    DUP 1 OP_SPLIT DROP
    DUP bytes-hex 02 bytes= IF DROP ELSE bytes-hex 03 bytes= verify THEN ;

: cr-code-digest ( bytes -- bytes )
    cr-check-identity 3 OP_SPLIT DROP bytes-hex 435202 bytes= IF
        bytes-hex 59431da83d03471d2e21ce9d2fa9371d28f2bbf5be06a51c4a4febace385d90f
    ELSE
        bytes-hex 7b163787ed4de8cfdbc0acfbde0c66ea30a841fecd0ebada0cf4c9e32ba285fa
    THEN ;

: cr-check-code ( bytes script -- )
    DUP script-size DUP 252 > verify 139 + 32768 < verify
    script>bytes bytes-sha256 SWAP cr-code-digest bytes= verify ;

layout: cr-lock-arguments ( identity:bytes holder:bytes code:script -- code holder identity identity code )

( Both editions push a 136-byte state and append the exact corresponding covenant. )
: cr-token-lock ( bytes bytes script -- script )
    cr-lock-arguments cr-check-code SWAP cr-check-holder bytes-cat
    bsv-empty SWAP bsv-push op-codeseparator SWAP bsv-cat-code ;

( The profile's lock length fits the fd CompactSize encoding. )
: cr-token-output ( cell bytes bytes script -- bytes )
    cr-token-lock DUP script-size 2 cell>le-bytes
    bytes-hex fd SWAP bytes-cat SWAP script>bytes bytes-cat
    SWAP cr-check-token-amount 8 cell>le-bytes
    SWAP bytes-cat ;

layout: cr-issue-arguments ( identity:bytes holder:bytes code:script amount:cell -- amount identity holder code )

: cr-issuance-output ( bytes bytes script -- bytes )
    cr-supply cr-issue-arguments cr-token-output ;
