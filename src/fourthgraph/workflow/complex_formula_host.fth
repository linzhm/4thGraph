\ Gforth compatibility for the deliberately narrow V2 complex profile.
\ The host checks all declared component bounds; this range word consumes
\ declarations but does not claim to enforce them in Gforth.
\ formula: has a two-input stack effect and uses the same body tokens as the
\ 4thGraph source.  Locals bind from the top of the stack, hence reverse order.
\ This uses Gforth (local) and Forth 2012 PARSE-NAME; it is not a sandbox or a
\ general implementation of all 4thGraph Forth declarations.
decimal
: range: begin bl word count s" ;" compare 0= until ;
: formula: : ;
: int+ + ;
: int- - ;
: int* * ;
: {: parse-name 2>r parse-name (local) 2r> (local)
     parse-name s" :}" compare if abort then 0 0 (local) ; immediate
: check-complex-host 1 cells 8 <> abort" V2 complex execution requires 64-bit Forth cells" ;
check-complex-host
