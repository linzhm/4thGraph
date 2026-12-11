REQUIRE sharded-flop-action.fth

\ Request: game and fee outpoints (72), prior game state (100), atom length
\ and description length (8 each), then the atom and described output bytes.
188 constant call-prepare-head
: call-prepare-literals ( -- count ) poker-seats 6 * 1+ ;

: call-piece-size ( cursor -- size ) { cursor -- }
    cursor c@ cursor 1+ c@ 8 lshift or
    cursor 2 + c@ 16 lshift or cursor 3 + c@ 24 lshift or ;

: call-copy-literal ( cursor end target limit -- size ) { cursor end target limit | size -- }
    cursor end 4 - > if -1 exit then
    cursor call-piece-size to size
    cursor 4 + size + end > target size + limit > or if -1 exit then
    cursor 4 + target size move size ;

: call-copy-run-sized ( atom size target doublings -- ) { atom size target doublings -- }
    atom target size move
    doublings 0 do
        target target size + size move size 2* to size
    loop ;

: call-copy-run ( atom size target -- ) 8 call-copy-run-sized ;

: call-expand-outputs ( atom size cursor end target limit doublings -- ok )
    { atom size cursor end target limit doublings | run-bytes -- }
    size doublings lshift to run-bytes
    call-prepare-literals 0 do
        cursor end target limit call-copy-literal dup 0< if drop 0 exit then
        dup cursor + 4 + to cursor target + to target
        i call-prepare-literals 1- < if
            target run-bytes + limit > if 0 exit then
            atom size target doublings call-copy-run-sized target run-bytes + to target
        then
    loop
    cursor end = target limit = and ;

: write-prepared-call ( request output atom-size description-size serialized -- length )
    { request output atom-size description-size serialized -- }
    request output 0 write-bet-header
    7 output 87 + c!
    request call-prepare-head + atom-size request call-prepare-head + atom-size +
    request call-prepare-head + atom-size + description-size +
    output output-start + output output-start + serialized +
    8 call-expand-outputs 0= if 0 exit then
    request 72 + output 101 + 100 move
    request 116 + @ output 101 + set-next-state
    output output-start + serialized + 4 erase
    output-start serialized + 4 + ;

: prepare-call-sized ( request output atom-size description-size -- length )
    { request output atom-size description-size | serialized -- }
    atom-size 1 < atom-size 500 > or
    description-size 148 < or description-size 500000 > or if 0 exit then
    request call-prepare-head + atom-size + description-size + memory-size >
    output request call-prepare-head + atom-size + description-size + < or if 0 exit then
    description-size call-prepare-literals 4 * - atom-size call-prepare-literals 1- * 256 * + to serialized
    serialized 113 < output output-start + serialized + 4 + memory-size > or if 0 exit then
    request output atom-size description-size serialized write-prepared-call ;

: call-and-prepare-flop ( request output -- length ) { request output -- }
    request input-base < request memory-size call-prepare-head - > or if 0 exit then
    request 104 + c@ 5 <> request 105 + c@ 1 <> or request 106 + c@ 2 <> or if 0 exit then
    request 116 + @ request 140 + @ <= if 0 exit then
    request output request 172 + @ request 180 + @ prepare-call-sized ;

export call-and-prepare-flop
