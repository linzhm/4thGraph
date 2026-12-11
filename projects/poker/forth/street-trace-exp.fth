REQUIRE closed-pots.fth
REQUIRE sha256-wasm.fth

\ Experimental six-seat Raise/Call trace. All input and state cells are u64 LE.
\ Request: count, close flag, button, six street caps, six prior contributions,
\ start state, then sixteen (actor, total) pairs with zero-filled unused pairs.
\ State: actor (6 means nobody), price, full-raise increment, pending mask, six wagers.
\ Result: seventeen states (including the start), followed by the 320-byte close plan.
16 constant street-slots
16777215 constant street-max-chip
120 constant street-start-offset
200 constant street-actions-offset
456 constant street-request-size
80 constant street-state-size
1360 constant street-plan-offset
1680 constant street-result-size
create street-close-request 153 allot

: street-cap ( request seat -- value ) cells 24 + + @ ;
: street-wager ( state seat -- value ) cells 32 + + @ ;
: street-pending ( state -- mask ) 24 + @ ;
: street-price ( state -- price ) 8 + @ ;
: street-increment ( state -- increment ) 16 + @ ;
: street-bit ( seat -- mask ) 1 swap lshift ;
: street-has-chips? ( request state seat -- flag ) { request state seat -- }
    request seat street-cap state seat street-wager > ;

: street-start-valid? ( request state -- ok ) { request state | actor mask cap wager prior funds -- }
    state @ to actor state street-pending to mask
    actor 0< actor 6 >= or mask 1 < or mask 63 > or if 0 exit then
    actor mask seat-in-mask 0= if 0 exit then
    state street-price 0< state street-price street-max-chip > or
    state street-increment 1 < or state street-increment street-max-chip > or if 0 exit then
    6 0 do
        request i street-cap to cap state i street-wager to wager
        request 72 + i cells + @ to prior
        cap 0< cap street-max-chip > or wager 0< or wager cap > or
        prior 0< prior street-max-chip > or or
        wager state street-price > or if 0 exit then
        funds cap + prior + to funds
        i mask seat-in-mask if wager cap = if 0 exit then
        else wager cap < wager state street-price < and if 0 exit then then
    loop funds 33554432 < ;

: street-responses ( request state actor -- mask ) { request state actor | mask -- }
    6 0 do
        i actor <> request state i street-has-chips? and if mask i street-bit or to mask then
    loop mask ;

: street-next ( actor mask -- seat ) { actor mask | seat -- }
    7 1 do
        actor i + 6 mod to seat seat mask seat-in-mask if seat exit then
    loop 6 ;

: street-step ( request action prev next -- ok ) { request action prev next | actor total cap price mask -- }
    action @ to actor action 8 + @ to total
    actor prev @ <> actor 6 >= or prev street-pending 0= or if 0 exit then
    request actor street-cap to cap prev street-price to price
    total cap > total prev actor street-wager <= or if 0 exit then
    prev next street-state-size move
    total price > if
        total price - prev street-increment < if 0 exit then
        request prev actor street-responses to mask mask 0= if 0 exit then
        total next 8 + ! total price - next 16 + !
    else
        total price cap min <> if 0 exit then
        prev street-pending actor street-bit invert and to mask
    then
    total next 32 + actor cells + ! mask next 24 + !
    actor mask street-next next ! 1 ;

: street-write-close ( request final plan -- ok ) { request final plan | record wager -- }
    6 street-close-request c! request 16 + @ street-close-request 1+ c!
    final street-pending street-close-request 2 + c!
    6 0 do
        street-close-request 3 + i 25 * + to record
        final i street-wager to wager
        1 record c! request 72 + i cells + @ record 1+ ! wager record 9 + !
        request i street-cap wager - record 17 + !
    loop
    street-close-request plan 6 close-round-record closed-plan-size = ;

: street-trace ( request output -- length ) { request output | count close prev next action -- }
    request input-base < request memory-size street-request-size - > or
    output request street-request-size + < or output memory-size street-result-size - > or if 0 exit then
    request @ to count request 8 + @ to close
    count 1 < count street-slots > or close 0< close 1 > or or
    request 16 + @ dup 0< swap 6 >= or or if 0 exit then
    close 0= count street-slots <> and if 0 exit then
    request request street-start-offset + street-start-valid? 0= if 0 exit then
    request street-start-offset + output street-state-size move
    output to prev
    street-slots 0 do
        prev street-state-size + to next request street-actions-offset i 16 * + + to action
        i count < if
            request action prev next street-step 0= if 0 exit then
        else
            action @ action 8 + @ or if 0 exit then
            prev next street-state-size move
        then
        next to prev
    loop
    output street-plan-offset + closed-plan-size erase
    close if
        request prev output street-plan-offset + street-write-close 0= if 0 exit then
    else
        prev street-pending 0= if 0 exit then
    then
    street-result-size ;

export street-trace

\ Build the isolated envelope's unsigned spend. Request: 892-byte statement,
\ 36-byte fee outpoint, 25-byte fixture P2PKH. Signing stays outside WASM.
892 constant street-statement-size
953 constant street-tx-request-size
160 constant street-candidate-size
create street-tx-inputs 72 allot

: street-envelope-draft ( request output -- length ) { request output | value amount -- }
    request input-base < request memory-size street-tx-request-size - > or
    output request street-tx-request-size + < or output memory-size street-candidate-size 2 + - > or
    if 0 exit then
    12 0 do
        request 60 + i cells + @ to amount
        amount 0< amount street-max-chip > or if 0 exit then
        value amount + to value
    loop
    value 0= value 33554432 >= or if 0 exit then
    request street-tx-inputs 36 move
    request street-statement-size + street-tx-inputs 36 + 36 move
    street-tx-inputs output 59 write-bet-header
    \ The shared writer reserves CompactSize(3). This fixed 59-byte lock uses CompactSize(1).
    value output output-start + ! 59 output 96 + c!
    32 output 97 + c!
    request street-statement-size output 98 + poker-sha256
    117 output 130 + c!
    request 928 + output 131 + 25 move
    street-candidate-size ;

export street-envelope-draft
