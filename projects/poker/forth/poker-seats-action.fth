\ One active roster per Poker WASM instance. Six is the legacy direct-export default.
create poker-seat-count 6 ,
create poker-seat-configured 0 ,
: poker-seats ( -- count ) poker-seat-count @ ;
: poker-stake ( -- satoshis ) poker-seats 260000 * ;
: poker-proof-count ( -- count ) poker-seats 4 * ;
: poker-hole-count ( -- count ) poker-seats 2 * ;
: poker-bundle-size ( -- bytes ) poker-seats 227 * 1+ ;
: poker-commitment-size ( -- bytes ) poker-seats 66 * ;

: poker-configure ( count -- accepted ) { count -- }
    count 2 < count 6 > or if 0 exit then
    poker-seat-configured @ if count poker-seats = if 1 else 0 then exit then
    count poker-seat-count ! 1 poker-seat-configured ! 1 ;
